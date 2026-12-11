# learning-loop Reference: Phase Mechanics & Code Walkthrough

> On-demand reference for the [`learning-loop`](SKILL.md) skill. SKILL.md holds the loop overview, the Ku substrate, the development lens, anti-patterns, key source files, and system layers; this file holds the per-phase mechanics (Phases 1–4, the Interaction Contract, parallel ActivityReport, binding relationships, service architecture, API routes) and the end-to-end code walkthrough.

---

## Phase 1: Exercise — The Directive

**What it is:** The teacher's directive. Instructions for what students should produce,
with an LLM prompt embedded for AI-assisted feedback. Authored and edited only in the
content vault (ADR-091 S2, S4): owned by no user, naming its teacher, hanging from the
PathSteps that list it. The app has no create, edit or requirement door for it.

**EntityType:** `EntityType.EXERCISE`
**Model:** `core/models/exercises/exercise.py` — `Exercise(Curriculum)` frozen dataclass
**DTO:** `core/models/exercises/exercise_dto.py`
**Neo4j label:** `:Entity:Exercise`

**Key fields:**
```python
exercise_number: int | None       # Human-readable number (set in YAML, e.g. exercise_number: 7).
                                  # Embedded in the downloaded .md worksheet's frontmatter so
                                  # the submission handler can read it back without a DB query.
instructions: str                 # Teacher's directive — ALSO used as LLM prompt
model: str                        # LLM to use (default "claude-sonnet-4-6")
scope: ExerciseScope              # CURRICULUM — the one scope (the vault grammar's `scope:`)
due_date: date | None             # Optional due date
enrichment_mode: EnrichmentMode | None  # ACTIVITY_TRACKING, IDEA_ARTICULATION, CRITICAL_THINKING
context_notes: tuple[str, ...]    # Reference materials (immutable)
form_schema: tuple[dict, ...] | None  # Inline form definition for structured submissions
expected_modality: SubmissionModality  # FILE_UPLOAD or STRUCTURED_FORM (auto-derived from form_schema)
```

**Two submission modes (typed by `SubmissionModality` enum):**

| Mode | `expected_modality` | `form_schema` | Student action | Submission content |
|------|---------------------|--------------|----------------|-------------------|
| **File upload** | `FILE_UPLOAD` | `None` | Uploads file (audio, text, image) | `file_path`, `processed_content` |
| **Inline form** | `STRUCTURED_FORM` | Present | Fills embedded form in PathStep | `metadata["form_data"]`, `processed_content` (JSON) |

`expected_modality` is auto-derived in `__post_init__`: if `form_schema` is set → `STRUCTURED_FORM`,
else → `FILE_UPLOAD`. The corresponding `UserEntry.modality` field records which path was actually used.
Both modes create `UserEntry` and trigger the same event pipeline (`FULFILLS_EXERCISE` /
`FULFILLS_REVISED_EXERCISE`, and the audience the entry names).

**One door — the content vault:** the vault file declares `title`, `instructions` and
`teacher` (required; `(Exercise)-[:REVIEWED_BY]->(User)`, a TEACHER or higher — ADR-091 S3);
`scope` is `curriculum` or absent (ingestion refuses any other value); the PathStep's
`exercise_uids:` writes `(PathStep)-[:HAS_EXERCISE]->(Exercise)`. No user owns an exercise.

**Services:**
```python
services.exercises                # ExerciseService — flat (no sub-services); ExerciseBackend holds the Cypher
```

**Backend (domain-specific Cypher):**
```python
# ExerciseBackend — domain-specific reads (it writes no exercise)
await backend.get_required_knowledge(exercise_uid)            # list KUs required (unscoped)
await backend.get_required_knowledge_for_user(exercise_uid, user_uid)  # same, through the PUBLIC audience; None = absent
await backend.get_exercises_for_curriculum(ku_uid, user_uid)  # exercises requiring a KU (a listing, drafts unlisted)
await backend.get_exercise_for_submission(submission_uid)     # FULFILLS_EXERCISE lookup
await backend.get_enrolled_ps_exercises_with_status(user_uid) # exercises of the PathSteps the user is on
await backend.get_ps_exercises_with_status(ps_uid, user_uid)  # One PathStep's exercises, with status
```

**PathStep detail page (reading-first):**

The PathStep detail page at `/explore/ps/{uid}` (`learning_loop_routes.py`) is a reading-first
column (`max-w-[760px]`, no sidebar; body rendered by `ui/explore/ps_detail.py`) matching the KU
reader design language. Alpine component
`pathstep` (in `static/js/ps-detail.js`) owns progress state (`not_started/learning/read`; `mastered`, the
only state shown as Completed, is the learner's derived `MASTERED` edge), bookmark toggle, and the
"Blocking dependencies" accordion (seeded from `get_prerequisite_statuses`: the step's whole published
prerequisite chain, a prerequisite met when mastered). A step is started only once that chain is
mastered (`PsPrerequisiteGate`, `/docs/roadmap/done/path-step-prerequisite-gate.md`): Start learning is
disabled while a row is Blocked, and every start and engage door refuses it. CSRF-protected mutation
endpoints:
- `POST /explore/ps/{uid}/progress` (`state=learning|read`) — start (gate, cap), mark as read, or with
  `review=true` take back a mark as read; the last two only on a step held in progress
- `POST /explore/ps/{uid}/bookmark` (`on=true|false`)
- `GET /explore/ps/{uid}/applied` — HTMX fragment: how the signed-in reader has applied what the step teaches
- `GET /explore/ps/{uid}/tasks` — HTMX fragment: tasks spawned from this PS for the current user

**Engage-to-spawn:** when the PS has TaskTemplates (`has_task_templates` in the inline x-data seed), "Start
learning" posts the start first and, once it lands, `POST /api/ps/{ps_uid}/engage` — spawning all
template instances — then fires `ps-engaged` to reload the tasks fragment. A refused start spawns
nothing; a failed engagement leaves the step Learning, with a toast.

For a signed-in visitor, the page's learning-loop section (`_learning_loop_section` in
`ui/explore/ps_detail.py`) HTMX-loads the `exercises` and `submissions-and-feedback` fragments
below. The `forms` fragments are registered in `learning_loop_routes.py`
(`create_learning_loop_fragment_routes`) but no page loads them yet (PLANNED tier,
`docs/roadmap/embedded-forms-fragment-staged.md`):

| Fragment Endpoint | Service Method | Renderer |
|---|---|---|
| `GET /learning-loop/ps/{ps_uid}/exercises` | `ExerciseService.get_exercises_for_path_step_with_status()` — a listing, so a draft exercise is unlisted (the PUBLIC audience with the publication gate); the step itself is the caller's anchor and is not publication-gated, as the embedding page opens a step by uid. One statement; the learner's turn-ins are read from whichever end holds fewer edges, her owned nodes or the exercise's turn-ins (`learner_turn_ins_subquery`) | `render_exercise_list()` with `from_ps` context |
| `GET /learning-loop/ps/{ps_uid}/submissions-and-feedback` | `LearningLoopQueryService.get_submissions_for_path_step()` — the learner's turn-ins on the step's current exercises, at most ten per exercise; one statement whose first part binds only what the learner owns (a `:User` uid seek, closed by `WITH DISTINCT`), so its cost is bounded by that, whatever the planner's statistics | `render_ps_submissions_and_feedback()` — one list, a row per turn-in with its reports under it |
| `GET /learning-loop/ps/{ps_uid}/forms` | `ExploreOrchestrator.get_forms_for_path_step()` → `FormTemplateService` | `render_embedded_forms()` — empty div when no forms linked |
| `POST /learning-loop/ps/{ps_uid}/forms/{template_uid}/submit` | `FormSubmissionService.submit_form()` | success card (outerHTML swap) or form re-render with error banner |

Renderers in `ui/learning_loop/` (`exercise_status.py`, `submissions_section.py`,
`embedded_forms.py`). Exercise status helpers shared with Library exercises tab (`/library/exercises`).
The pill is `ExerciseStanding` (`core/models/enums/pipeline.py`), read from the learner's NEWEST
turn-in on the exercise by the GradeBook line's own rule (`ExchangeStatus.derive` over its status
and whether a report stands on it — that turn-in's own newest report, never another turn-in's):
Revision Requested ("View Revision →", the revision answering the turn-in) > Feedback Available
("View Report →") > Submitted ("View Submission →"), plus Approved ("View Submission →", the
approved work) when the turn-in is `completed` and a revision answers it. With no turn-in, In
Progress ("View Entry →") > Not Submitted ("Submit →"): a turn-in outranks a draft. "In Progress"
is the vault living entry's `fulfills_exercise_uid` intent property with no `FULFILLS_EXERCISE`
edge (`has_in_progress` / `in_progress_uid` on `ExerciseStatusRow`); its action link opens the
living entry at `/gradebook/{uid}`. The pill and the GradeBook line agree on every exercise both
draw, but approved work (the line's "Feedback received") — `tests/integration/test_exercise_pill.py`.

Forms are linked to PathSteps via `(PathStep)-[:EMBEDS_FORM]->(FormTemplate)`, authored in the content vault as an
Edge YAML file (`relationship: EMBEDS_FORM`, ADR-091). The (staged) forms fragment returns an empty `<div>` when no
forms are linked.

The Submissions & Feedback section lists the learner's turn-ins on the step's current exercises
(`(user)-[:OWNS]->(sub)-[:FULFILLS_EXERCISE]->(ex)<-[:HAS_EXERCISE]-(ps)`), wherever each was
handed in from — the set the pill reads — not those an Interaction records as made during the step
(ADR-051 amendment 2026-12-03; `INTERACTION_DURING` stays written, read by nothing yet). One row per
turn-in: the exercise's newest wears the pill's own badge, every other "Earlier version"; each
report is a plain-text line saying what it did (`REPORT_OUTCOME_WORDS`, keyed by
`AssessmentOutcome`, in `ui/learning_loop/report_words.py` — the report page's header wears the
same words) with "View Report →"; past ten on an exercise, a line opens its exchange. The
section has no action of its own: the pill's "View Revision →" is the way to the revision. `PathStepSubmissionRow` (with `PathStepSubmissionReport`) in
`core/ports/query_types.py` defines the return shape; `tests/integration/test_step_submissions_section.py`.

Unauthenticated visitors see simple exercise links (no status, no submissions/feedback).

**Library surface — one discovery path:** the exercises hanging from the PathSteps the
learner is in progress on, `(ps)-[:HAS_EXERCISE]->(exercise)` + `(user)-[:IN_PROGRESS]->(ps)`.
`ExerciseService.get_student_exercises_with_status()` reads it; the Library Exercises page
calls this method via `GET /library/exercises` (the Library hub at `/library` links to this
child page).

**Graph pattern:**
```cypher
(ps:Entity:PathStep)-[:HAS_EXERCISE]->(exercise:Entity:Exercise)  // scope: 'curriculum'
(exercise)-[:REVIEWED_BY]->(teacher:User)
(exercise)-[:REQUIRES_KNOWLEDGE]->(ku:Entity:Ku)
(user:User)-[:IN_PROGRESS]->(ps)
```

**Download worksheet — frictionless submit flow:**

`GET /api/exercises/md?uid=` downloads a Markdown worksheet (`adapters/outbound/exercise_renderer.py`)
with YAML frontmatter pre-filled from the session:

```markdown
---
exercise_uid: ex.mindfulness.small-steps-design
exercise_number: 7
user_uid: user_abc123          ← pre-filled from authenticated session
revision: 1                    ← student increments for resubmissions
---
# Exercise Title
...
```

The student fills in responses and submits the file at `POST /api/user-entries/upload`.
The exercise link is carried by the `fulfills_exercise_uid` form field (set by the `/submissions/submit`
form via the exercise selector or the `?exercise_uid=` deep-link hidden field); the revision
is minted server-side by the turn-in writer (`UserEntryBackend.create_with_exercise_link()`). The current upload endpoint
does **not** parse the worksheet's YAML frontmatter — that auto-detection is not implemented
here; the pre-filled frontmatter is for the student's reference.

**Student-facing routes:**
- `GET /exercises/get?uid=` — detail page: metadata, form field prompts, instructions, Submit + Download buttons
- `GET /api/exercises/md?uid=` — Markdown worksheet download (pre-filled frontmatter)
- `POST /api/user-entries/upload` — HTMX upload endpoint; exercise link via the `fulfills_exercise_uid` form field

> **Critical (ADR-054):** The teacher review queue is assembled from the entry's feedback request
> to the teacher — `SUBMITTED_TO_GROUP` to a group they own, or `SUBMITTED_TO_TEACHER` to them
> (ADR-088 §9) — not by the student's group membership
> (`MEMBER_OF`) or by exercise ownership: `TeacherReviewService.get_review_queue()` →
> `UserEntryBackend.get_review_queue_by_groups()` enumerates `feedback_requests_subquery`
> (`(teacher)-[:OWNS]->(:Group {is_active: true})<-[:SUBMITTED_TO_GROUP]-(entry:UserEntry)`
> UNION `(entry)-[:SUBMITTED_TO_TEACHER]->(teacher)`) where
> `entry.pipeline = 'teacher_review'`, one row per entry however many of the teacher's groups it
> asks. (A `(teacher)-[:OWNS]->(exercise)` traversal is NOT the queue path — it hides valid
> group-submitted entries.)
> Its rule is THE needs-review rule: the per-student page's Needs Review bucket
> (`TeacherOrchestrator.get_bucketed_student_submissions`) reads the queue's rows for the
> entries the student's list holds (`get_review_queue_for_student_entries` — each uid sought by
> its index, kept only if the student owns it and it asks this teacher), and both reads compose
> the queue's one tail text (`_review_queue_tail`), so the queue and the student page share one
> copy-revision collapse and cannot drift; a student with no entry asking the teacher sends
> neither read. The same rule with `status_filter='revision_requested'` is the queue's
> **Waiting for resubmit** view (`/teaching/queue?view=waiting`) AND the per-student Revision
> Requested bucket AND `GET /api/teaching/review-queue?status=revision_requested` — there is no
> dedicated waiting query, so a teacher-visible resubmit moves the lineage from Waiting back to
> Needs review.
> That read alone keeps an entry only while the revision answering it is still to do
> (`build_revision_state`; an entry with no revision stays): one its student turned in
> against, or answered with a later version, leaves Waiting — and buckets to Completed on the
> student page.
> Separately, because `Exercise` extends `Curriculum(Entity)` — NOT `UserOwnedEntity` — it has
> no `user_uid`; it carries `owner_uid` (None for CURRICULUM scope), and the owning teacher is
> resolved via the OWNS edge. `UserEntryBackend.get_exercise_context()` reads
> `COALESCE(teacher.uid, exercise.user_uid)` because it serves RevisedExercise too, which is
> user-owned (see "Ownership Queries" in the neo4j-cypher-patterns skill).

**Loop role:** Exercise is the *how* — it operationalizes Ku into a concrete task.
Its `instructions` field serves double duty: directive for the student AND prompt for
the AI when generating feedback. This is the bridge between knowledge and evaluation.

---

## Phase 2: UserEntry — The Student's Work

**What it is:** The student's artifact. Any user-authored content — an uploaded file
(audio, text, image), a structured form, or free-form text — that is optionally
processed and then evaluated. ADR-054 collapsed the former `Submission` / `ExerciseSubmission`
/ `JeInput` / `JeOutput` split into this one type, discriminated by a `pipeline` field.

**EntityType:** `EntityType.USER_ENTRY` (always — forced in `__post_init__`)
**Model:** `core/models/user_entry/user_entry.py` — `UserEntry(UserOwnedEntity)` frozen dataclass
**Neo4j labels:** `:Entity:UserEntry`
**UID prefix:** `ue_` (e.g. `ue_3f9a0c41d2e87b65`)

> **Note:** of the three Journals surfaces only periodic notes are UserEntries
> (`metadata["entry_kind"]`, `UserEntryService.ensure_periodic_note`). The journal AI doors run
> on `JournalService` (`core/services/journal/`, the journals skill); `/journals/upload` writes
> to `je_out/` and creates no `UserEntry` (ADR-073), and a saved discussion is a
> `:ConversationSession` (ADR-078). `Pipeline.TRANSCRIBE_AND_STRUCTURE` is legacy, preserved
> for existing nodes.

**Key fields (added on top of `UserOwnedEntity`):**
```python
# File storage — all nullable; a text-only entry has none of these
original_filename: str | None
file_path: str | None
file_size: int | None
file_type: str | None               # MIME type: "audio/mpeg", "text/plain"

# Processing
pipeline: Pipeline = Pipeline.NONE  # Dispatch discriminator (default NONE):
                                    #   NONE | TRANSCRIBE | TRANSCRIBE_AND_STRUCTURE | LLM_SUMMARY
                                    #   | EXTRACT_ACTIVITIES | TEACHER_REVIEW | REFERENCE | KNOWLEDGE
processing_started_at: datetime | None
processing_completed_at: datetime | None
processing_error: str | None
processed_content: str | None       # Transcribed/enriched text — the evaluable content
processed_file_path: str | None
instructions: str | None            # Pipeline-specific instructions (e.g. LLM prompt)
max_retention: int | None           # FIFO cleanup limit (None = permanent)

# Modality — HOW the entry was created (orthogonal to pipeline)
modality: SubmissionModality | None  # FILE_UPLOAD | STRUCTURED_FORM (None for text-only)
```

> **Revision tracking is edge-authoritative, node-mirrored (ADR-054).** `revision_number` is
> not a field on the frozen `UserEntry` dataclass. The authoritative value lives on the
> `FULFILLS_EXERCISE {revision}` edge (and the parallel `FULFILLS_REVISED_EXERCISE {revision}`
> edge for revision-cycle entries): `UserEntryBackend.create_with_exercise_link(entry, exercise_uid)`
> mints it inside the one statement that creates the entry and its edges — one more than the
> highest revision among the owner's entries already fulfilling the root exercise, read under
> the root's write-lock from whichever end holds fewer edges, her owned nodes or the root's
> turn-ins (`learner_turn_ins_subquery`, as the step page reads them). It is a max, not a count
> (a deleted entry leaves a gap; a count would mint a number a living entry already carries),
> and concurrent turn-ins of one pair take distinct numbers. A second attempt against the same
> exercise creates a new `UserEntry` whose edge carries `revision=2`. A target that is not an
> exercise is a not-found and writes nothing. The same statement stamps the snapshot
> `turn_in_revision` onto the node beside the exercise snapshot, so the version outlives the
> exercise (Submit & Share arc R12), and titles an untitled
> turn-in `"{root exercise title} v{revision}"` — a title the student typed is kept (the PR 7
> ruling: the title is the student's; every surface prints "`<exercise> · v<N>`" beside it from the
> snapshot, `ui/learning_loop/turn_in_label.py`). **Post-create**,
> `UserEntryExerciseLinker.process_exercise_submission()` (fired via the `UserEntryCreated` event
> → `exercise_handler`) only checks that a turn-in on a RevisedExercise comes from the student
> it is addressed to (`WRONG_STUDENT`) and writes nothing. There is no
> `revision_number` node property on a UserEntry.

**SubmissionModality vs Pipeline:** `SubmissionModality` records *how* the submission was
created (file upload vs structured form). `Pipeline` records *what* happens to it.
They are orthogonal — a form submission can still be part of a pipeline.

**One type, pipeline-discriminated:**

| `pipeline` | Typical entry | Processing |
|-----------|---------------|-----------|
| `NONE` | Plain text/file entry | None |
| `TRANSCRIBE` | Audio upload | Audio → text (Deepgram) |
| `TRANSCRIBE_AND_STRUCTURE` | Legacy (existing nodes only) | Audio → transcribed entry → LLM-structured second entry |
| `LLM_SUMMARY` | Text/file to summarize | LLM summary |
| `EXTRACT_ACTIVITIES` | Journal entry with DSL lines | Activity extraction with `EXTRACTED_FROM` provenance (ADR-069) |
| `TEACHER_REVIEW` | Exercise turn-in | None — routed to a teacher review queue via `SUBMITTED_TO_GROUP` (the feedback request, ADR-088 §2 — the only pipeline that writes one) |
| `REFERENCE` | Reserved: stored exemplars | None — stored as-is, excluded from UserContext |
| `KNOWLEDGE` | Vault `knowledge/` notes | None — stored as-is; feeds UserContext through retrieval |

**One create method (`UserEntryService.create_entry()`):**
(`/journals/upload` is zero-persistence — it processes to `je_out/` without creating a
UserEntry, and there is no bytes-to-disk `submit_file()` helper — ADR-073.)
```
FILE UPLOAD PATH                            INLINE FORM PATH
POST /api/user-entries/upload               POST /api/user-entries/form
 → builds UserEntryCreateRequest             → builds UserEntryCreateRequest
   (file metadata: name/size/type)             (form_data carried in metadata)
        ↓                                            ↓
        └──────────────► UserEntryService.create_entry() ◄──────────────┘
                                  │
   builds UserEntry (status: SUBMITTED for pipeline=TEACHER_REVIEW — service-owned,
     any other authored status rejected; else authored request.status wins when set
     — e.g. vault frontmatter — falling back to ACTIVE)
   persists node — create_with_exercise_link() for TURN-INS (fulfills_exercise_uid
     set + no caller uid — the Submit page, and a vault note's frozen copy):
     → FULFILLS_EXERCISE {revision} → root Exercise (always)
     → FULFILLS_REVISED_EXERCISE {revision} → RevisedExercise (revision cycles only)
     → stamps the turn-in snapshot on the entry: turn_in_exercise_uid (the root's
       uid) + turn_in_exercise_title — THE exchange key (GradeBook lines, /exchange,
       the queue's copy collapse, report titles all group on it), so an exchange
       outlives its exercise's DETACH DELETE and shows "Exercise removed"
       (Submit & Share arc R12)
     (a caller-supplied uid — every vault note has one from its first sync — is
      the VAULT LIVING ENTRY instead: a draft, idempotent upsert, intent stored as
      the fulfills_exercise_uid node property, NO edge/revision/Interaction, never
      a link (R9) — `status: submitted` files a frozen copy through the turn-in
      path, stamped submitted_from_uid + submission_fingerprint; see
      docs/patterns/UNIFIED_INGESTION_GUIDE.md § Vault notes are drafts)
   creates Interaction audit record (turn-ins only)
   resolves audience + shares (UnifiedSharingService) — skipped for a living entry
   publishes UserEntryCreated event
```

**Processing is a separate, explicit step.** The upload / form routes *only* call
`create_entry()` — they do not run a pipeline. To process an entry,
`POST /api/user-entries/process` (JSON body: entry `uid` + optional per-run `pipeline` and
`instructions` overrides) invokes `UserEntryProcessingService.process(entry)`, which
dispatches on the entry's pipeline — the stored one, or the request's override, which the
door refuses (422) on an entry sent for review (stored `teacher_review`: a run would rewrite
the turn-in's status and take it off the teacher's queue): audio →
Deepgram transcription, text/file → LLM summary/structuring, then
`update_processed_content()` writes `processed_content` and advances status to `COMPLETED`
(or marks `FAILED`). Entries with `pipeline=NONE`/`TEACHER_REVIEW` need no processing.

> **FULFILLS edges & revision.** `UserEntryBackend.create_with_exercise_link()` writes
> `FULFILLS_EXERCISE {revision}` to the **root Exercise** regardless of which node was
> submitted against (it resolves a `RevisedExercise` to its original via `REVISES_EXERCISE`);
> for revision-cycle entries it additionally writes `FULFILLS_REVISED_EXERCISE {revision}` to
> the revision node. The edge is the authoritative `revision`; the same statement stamps the
> `turn_in_revision` snapshot on the node (see above). `UserEntryExerciseLinker` writes nothing.

**Status:** `create_entry()` sets `SUBMITTED` for `pipeline=TEACHER_REVIEW` (so the entry enters
the teacher review queue) and `ACTIVE` otherwise. `UserEntryProcessingService` advances processed
entries to `COMPLETED` (via `update_processed_content()`) or marks them `FAILED` on error. There
is no central status-transition chokepoint method — status is set at the create / process / review
steps that own it.

**API routes:**
- `POST /api/user-entries/upload` — file upload (multipart form-data)
- `POST /api/user-entries/form` — structured form data (JSON)
- `POST /api/user-entries/process` — run the entry's pipeline (JSON: `uid` + optional `pipeline` / `instructions` overrides; a `pipeline` override on an entry sent for review is a 422)

**Services:**
```python
services.user_entry            # UserEntryService facade — create/read/update/delete
services.user_entry_processor  # UserEntryProcessingService — pipeline dispatch
                               #   (transcribe, summarize, transcribe-and-structure)
```

**Backend (domain-specific Cypher):**
```python
# UserEntryBackend — :UserEntry node CRUD, exercise linking, review queue, assessment
await backend.create_with_exercise_link(entry, exercise_uid)            # node + FULFILLS_* edges + revision mint, one statement
await backend.count_entries_for_exercise(user_uid, exercise_uid)        # attempt count (learning-loop handler)
await backend.get_review_queue_by_groups(teacher_uid, status_filter)  # teacher queue
await backend.get_review_queue_for_student_entries(teacher_uid, student_uid, entry_uids, status_filter)  # the queue's rows for one student's named entries (the student page's buckets; the same tail text)
await backend.get_exercise_context(...)                                 # OWNS/COALESCE teacher
```

> **Sharing is entity-agnostic (ADR-042).** `UserEntry` carries no SHARES_WITH Cypher of its
> own. All sharing goes through `UnifiedSharingService` → the entity-agnostic `SharingBackend`
> (`create_share`, `delete_share`, `update_visibility`, `query_shared_with_me`,
> `query_shared_by_me`, `create_group_share`, `delete_group_share`, `create_group_submission`);
> the post-create Share / Stop-sharing door is `EntrySharingService` (ADR-088 §6).

**Access:** `ContentScope.USER_OWNED`. Default `PRIVATE`. Sharing via
`UnifiedSharingService` — the share links are the grant; `visibility` is public-or-not
(ADR-088 §4).

**Loop role:** the turn-in UserEntry is the *evidence* — the student's demonstration of
engagement with the Ku. Teachers read the student's `content` (the review card and the offline
export show it, with a filename fallback for an upload); AI report generation reads
`processed_content` when a pipeline has filled it, else `content`.
Without it, the loop has no student voice.

---

## The Interaction Contract — Curriculum Context at Submission Time

When `UserEntryService.create_entry()` creates an exercise-linked `UserEntry`,
it calls `_create_interaction_record()` which persists an **Interaction** node
recording that a submission happened against a given exercise.

**EntityType:** `EntityType.INTERACTION`
**Model:** `core/models/interaction/interaction.py` — `Interaction(UserOwnedEntity)`
**Service:** `core/services/interaction/interaction_service.py` — `InteractionService`
**UID prefix:** `ia_`
**Enums:** `InteractionType` (EXERCISE_SUBMISSION, KU_VIEW, PATH_STEP_COMPLETION, FORM_SUBMISSION),
`InteractionResult` (PENDING → SHARED_WITH_TEACHER → REPORT_GENERATED → COMPLETED, FAILED
from pre-report states — forward-only, driven by the report pipeline)

**What it captures (ADR-054; PathStep context included).**
`_create_interaction_record()` builds the Interaction with:
- `interaction_type`: `InteractionType.EXERCISE_SUBMISSION`
- `target_uid`: the Exercise UID being submitted against
- `source_entity_uid`: back-pointer to the `UserEntry` UID — indexed
  (`interaction_source_entity_uid_idx`): every result transition finds the record by it
- `context_path_step_uid`: from the request's `about_path_step_uid` (the PS page's
  Submit → flow carries it as a hidden form field) — nullable when the submission
  didn't come from a PathStep context. It must name a published PathStep:
  `AudienceResolver.validate_references` admits it (`PATH_STEP_FAR_END`,
  `link_edge_guard`) before the entry is written, and anything else refuses the
  whole entry as the PathStep not found

> **Registry requirement (found the hard way):** `create_relationships_batch` validates
> every edge against `LABEL_CONFIGS` in `core/models/relationship_registry.py`. Interaction
> has its own `INTERACTION_CONFIG` there (RECORDS / INTERACTION_DURING / INTERACTION_WITHIN).
> Before it existed, every context edge was rejected as "invalid for Interaction" and the
> audit nodes were persisted as orphans — silently, because creation is fire-and-forget.
> Pinned by `tests/integration/user_entry/test_interaction_record.py`.

> **Still not wired:** LearningPath context (`context_learning_path_uid` →
> `INTERACTION_WITHIN`) — no caller passes it yet; open follow-up (see ZPD/Askesis below).

**Graph relationships:**
```cypher
(interaction)-[:RECORDS]->(submission)           // back-pointer to source artifact — created today
(interaction)-[:INTERACTION_DURING]->(pathstep)  // created when about_path_step_uid rides the submission
(interaction)-[:INTERACTION_WITHIN]->(lp)        // only if context_learning_path_uid is set (currently unset)
```

**Why a separate node, not fields on UserEntry?** Interaction is queryable as
a first-class graph node — you can traverse all interactions for a PathStep, or find
every student who submitted while enrolled in a given LearningPath. Embedding those
fields in UserEntry would bury them.

**Result lifecycle (ADR-051 Phase 2):** `result_status` transitions
forward-only as the report pipeline progresses. `SHARED_WITH_TEACHER` is recorded
directly by `UserEntryService.create_entry` after a successful TEACHER_REVIEW share;
the rest are event-driven via `core/events/handlers/interaction_result_handler.py`:
`EntryReportGenerated` (AI report) and `UserEntryRevisionRequested` (revision report)
→ REPORT_GENERATED; `ReportSubmitted` (terminal approving feedback — `submit_report`
marks the submission COMPLETED+APPROVED) and `UserEntryApproved` (post-revision
approval) → COMPLETED; `UserEntryProcessingFailed` → FAILED. The transition guard
lives on `InteractionResult.allowed_from()` and runs server-side in
`InteractionBackend.update_result_status_for_entry`, which reads the status under the
record's write lock — stale events are logged no-ops, and of two events handled at once
the second is decided on what the first committed.

**Phase 2 (deferred):** ZPD and Askesis will query Interaction nodes to reason about
*situated learning trajectories* — not just what a student submitted but where in the
curriculum they were when they submitted it.

**Implementation note:** Interaction creation is best-effort — a failure never blocks
the submission. `UserEntryService._create_interaction_record` returns without writing when
`interaction_service` is unset, and logs a warning (a `# safety-net:` catch) rather than
failing the request.

**See:** `docs/decisions/ADR-051-user-interaction-contract.md`

---

## Phase 3: EntryReport — The Response

**What it is:** The evaluation of a submitted artifact. The loop's reply to the student's work.

### ENTRY_REPORT — Response to an Artifact

**EntityType:** `EntityType.ENTRY_REPORT`
**Model:** `core/models/report/entry_report.py` — `EntryReport(UserOwnedEntity)` frozen dataclass
**Neo4j label:** `:Entity:EntryReport`
**Inherits:** `UserOwnedEntity` directly — NOT UserEntry. The class adds report-specific fields on top.

**Key fields:**
```python
processed_content: str | None                         # LLM/teacher-generated feedback (written by create_report_node as processed_content: $feedback)
report_generated_at: datetime | None
# GRAPH-NATIVE: projected from the REPORT_FOR edge on read (not a stored node property).
# EntryReportBackend.get / list_for_submission hydrate it via
# `OPTIONAL MATCH (n)-[:REPORT_FOR]->(sub) RETURN n{.*, subject_uid: sub.uid}`.
subject_uid: str | None                           # UID of the submission being evaluated
processor_type: ReportSource | None              # HUMAN (teacher) | LLM (AI)
assessment_outcome: AssessmentOutcome | None       # APPROVED | NEEDS_REVISION | AI_EVALUATED
report_file_path: str | None                       # Path to uploaded .md file (HUMAN) or generated output (LLM)
assessment_score: float | None                     # 0.0-1.0 when the exercise carries a scoring rubric
author_uid: str | None                             # the teacher for HUMAN reports; None for LLM
```

The report body is `processed_content`; the inherited `Entity.content` is reserved for
user-drafted text. The owner (`user_uid`) is the student.

`assessment_outcome` (`AssessmentOutcome` enum from `learning_enums.py`) makes each report
self-describing — the report records what decision was made, not just feedback text.

**Two sources — same EntityType, different ReportSource:**

| Source | Service | ReportSource | AssessmentOutcome | Trigger |
|--------|---------|---------------|-------------------|---------|
| Teacher submits `.md` file | `TeacherReviewService.submit_report()` | `HUMAN` | `APPROVED` | Teacher uploads feedback file at `/teaching/review/{uid}` |
| Teacher requests revision | `TeacherReviewService.request_revision()` | `HUMAN` | `NEEDS_REVISION` | The exercise's named teacher (`REVIEWED_BY`) fills the revision form (instructions + categorized feedback points — rows `revisionForm` copies from the server-rendered template row — + rationale); the service reads the exercise from the gated detail and files EntryReport + RevisedExercise atomically. Work with no exercise gets a report only, and another teacher holding the work through a group is refused (ADR-091 N7, N8) — the review page shows the same sentence in place of the form |
| AI | `EntryReportService.generate_report()` | `LLM` | `AI_EVALUATED` | Exercise has `instructions` (via `UnifiedLLMCaller`) |

**One teacher feedback door — the review page (ADR-091 N1):** `/teaching/review/{uid}` accepts a `.md` file upload (multipart/form-data). File content → `processed_content` (the report body); path → `report_file_path`. Students download via `GET /api/reports/{report_uid}/download`. The teacher writes the reply on their own computer; only its delivery is in the app.

**Graph pattern:**
```cypher
(student:User)-[:OWNS]->(report:Entity:EntryReport {   // the writer makes the STUDENT the owner (user_uid); author_uid is the teacher
    processor_type: 'human',            // or 'llm'
    assessment_outcome: 'approved',     // or 'needs_revision' or 'ai_evaluated'
    visibility: 'shared',               // stamped by the writer; no read honours it (a report is an owner read, ADR-088 §3)
    processed_content: 'Your analysis shows...'  // LLM/teacher-generated feedback body
})
(report)-[:REPORT_FOR]->(submission:Entity:UserEntry)  // subject_uid is projected from this edge on read
// no share link: the student reads the report as its OWNER (user_uid + OWNS) — feedback lives in the GradeBook, never on the Shared page (Submit & Share arc R3)
```

**Structural position:** Leaf domain. One submission in, one report node out.
Reads go through `EntryReportBackend` (typed fetches — `get`, `list_for_submission`);
writes (teacher + AI) go through `EntryReportBackend.create_report_node`. Both are reached via
`EntryReportService`, the single service entry point.

**The Revision Cycle (Phase 3 → 4 → 2 → 3):**

After reviewing a submission, the teacher has three outcomes via `TeacherReviewService`
(`core/services/report/teacher_review_service.py`, protocol: `TeacherReviewOperations`
in `core/ports/report_protocols.py`):

| Action | Method | AssessmentOutcome | Allowed From Status | Event Published | Result |
|--------|--------|-------------------|---------------------|-----------------|--------|
| Write report | `submit_report()` | `APPROVED` | `SUBMITTED`, `ACTIVE` | `ReportSubmitted` | `EntryReport` created, loop continues |
| Request revision | `request_revision()` | `NEEDS_REVISION` | `SUBMITTED`, `ACTIVE` | `UserEntryRevisionRequested` + `RevisedExerciseCreated` + `RevisedExerciseEmbeddingRequested` | **One statement**: EntryReport + RevisedExercise created together or not at all, by the exercise's named teacher only; the statement re-decides `FULFILLS_EXERCISE` + `REVIEWED_BY` |
| Approve | `approve_report()` | — (no report created) | `REVISION_REQUESTED` | `UserEntryApproved` | Loop closes for this exercise |

**Cypher-level status guards, under the entry's lock:** each of the three statements
takes the entry's write lock where it first writes (`lock_entry`, ADR-087's `_sg_lock`
sentinel), after its reads of other nodes, and then reads the status once, from the entry
matched again after the lock (`WHERE locked.status IN $allowed_from_statuses`: the second
match is bound after the lock, so no plan reads its status before it). The service passes the allowed
source statuses; if the guard rejects, the query returns empty results and the service
returns a validation error (not "not found", since `_verify_entry_asks_teacher` already
confirmed existence). Of two sends at once for one entry, the second waits for the first,
reads the status it wrote, and is refused as a second send made after it is: one report, one
revision, one approval, one event of each kind, mastery written once
(`tests/integration/test_review_writes_sent_at_once.py`). The supersession guard
(`SUPERSEDED_COPY`) reads the student's copies in the entry's lineage before the lock, which
does not cover them; a send its status refuses pays those reads.

Each feedback round creates a new `EntryReport` entity via `REPORT_FOR` —
revision cycles are traceable as first-class graph entities. The loop publishes
`ReportSubmitted`, `UserEntryRevisionRequested`, and `UserEntryApproved` events.
Each rings the student's bell: the handlers in
`core/events/handlers/report_notification_handler.py` write a `:Notification`
node (kind = `NotificationType`) naming the entity it is about
(`source_type` + `source_uid`), and the card on `/notifications` links to that
entity's detail page — a feedback or revision bell opens its EntryReport, an
approval the entry, revision instructions the RevisedExercise, and an admin's
activity report (`ActivityReportWritten`) the report itself.

---

---

## Parallel Reporting: ActivityReport — Response to Activity Patterns

> **Not a loop phase.** ActivityReport closes a feedback loop over *lived activity* across
> a time window. It shares the same pedagogical purpose as EntryReport (work → response),
> but is **structurally separate**: different services, different routes, and explicitly
> excluded from `LearningLoopEventHandlerService` and `LearningLoopQueryService`.

### ACTIVITY_REPORT — Response to Activity Patterns

**EntityType:** `EntityType.ACTIVITY_REPORT`
**Model:** `core/models/report/activity_report.py` — `ActivityReport(UserOwnedEntity)` frozen dataclass
**Neo4j label:** `:Entity:ActivityReport`
**Inherits:** `UserOwnedEntity` **directly** — NO file fields by design

**Key fields:**
```python
processor_type: ReportSource | None    # AUTOMATIC | LLM | HUMAN
subject_uid: str | None                 # user whose activity was reviewed
time_period: str | None                 # trailing "7d"…"90d" | calendar "2026-W37" / "2026-09"
period_start: datetime | None
period_end: datetime | None             # fixed for a calendar period
data_cutoff: datetime | None            # < period_end = a partial report
domains_covered: tuple[str, ...]        # which activity domains included
depth: str | None                       # "summary" | "standard" | "detailed"
processed_content: str | None           # LLM output or human-written feedback (immutable)
processing_error: str | None

# Annotation fields (Phase 2) — user adds voice alongside AI synthesis
user_annotation: str | None             # Additive commentary
user_revision: str | None              # User-curated replacement for sharing
annotation_mode: str | None            # "additive" | "revision" | None
annotation_updated_at: datetime | None
```

**Three sources — same EntityType:**

| Source | Service | ReportSource | Trigger |
|--------|---------|---------------|---------|
| Generated on request | `ProgressReportGenerator.generate()` | `LLM` (`AUTOMATIC` on LLM failure → programmatic fallback) | The request form (where the calendar toolbar's "Report for …" pill lands), or the detail page's "Regenerate" (`POST /activity-reports/for`) — never a schedule |
| Admin writes | `ActivityReportService.submit_report()` | `HUMAN` | Admin reviews snapshot |

**Structural position:** Cross-domain aggregator. Cannot fit the leaf domain model
because it reads across all 6 Activity Domain backends **and** the Curriculum track
(KU mastery, LP progress, active PS). `ProgressReportGenerator` accepts a
`UserContextBuilder` and calls `build_rich(user_uid, window=...)` — the MEGA-QUERY
with the activity window applied to its activity sections. This gives the generator access to full graph
neighbourhoods across both tracks. `ActivityReportService.create_snapshot()` uses
the same method.

**LLM generation flow:**
```
1. Call `context_builder.build_rich(user_uid, window=...)` — the MEGA-QUERY with
   activity window; `context.entities_rich` covers all 6 Activity Domains;
   `context.knowledge_units_rich`, `context.enrolled_paths_rich`,
   `context.active_path_steps_rich` cover the Curriculum track
2. Cross-reference active Insights (a current-only read — a closed calendar
   period's report carries none, nor the life-path / ZPD / knowledge analyses;
   see `/docs/architecture/REPORT_ARCHITECTURE.md`)
3. Send stats as JSON context to LLM via activity_feedback.md prompt template
4. LLM returns qualitative analysis with patterns, trends, recommendations
5. Create ActivityReport with processed_content = LLM output
6. Graceful fallback: if LLM fails → ReportSource.AUTOMATIC + programmatic markdown
```

**Prompt template:** `core/prompts/templates/activity_feedback.md`

---

## Phase 4: RevisedExercise — The Targeted Revision

**What it is:** A teacher-created revision of an Exercise that addresses specific gaps
identified in `EntryReport`. Forces a reflection step between feedback and
resubmission.

```
PathStep → Exercise v1 → UserEntry v1 → EntryReport v1
                                              ↓
                                        RevisedExercise v2 → UserEntry v2 → ...
```

**EntityType:** `EntityType.REVISED_EXERCISE`
**Model:** `core/models/exercises/revised_exercise.py` — `RevisedExercise(UserOwnedEntity)` frozen dataclass
**DTO:** `core/models/exercises/revised_exercise_dto.py`
**Neo4j label:** `:Entity:RevisedExercise`

**Key design:**
- Inherits `UserOwnedEntity` (NOT Curriculum) — needs `user_uid` but not 21 Curriculum fields
- `ContentOrigin.USER_CREATED` — teacher-authored content targeted at a specific student, not shared curriculum
- Teacher-owned, student-targeted (student visibility via `student_uid` field: its search and by-uid read answer the owner and the addressee, `OWNER_OR_ADDRESSEE`)
- Found on `/search` by Type ("Revised exercises") — opened as `/search?entity_type=revised_exercise` by the GradeBook's "Your revisions", the revision page's "All your revisions →" and, for a teacher, the review queue's Waiting view: each card names its state under the one rule (`build_revision_state`): "To do"; "Turned in" — the student's own turn-in against it, or a later version of the revision's exercise (`original_exercise_uid`) handed in after it was sent, whatever reviewer it asks; "Closed: work approved" ("Closed: you approved" to the teacher) — the revision's own stamp, `answer_approved_at` (node state), which the approval writes on each revision answering the entry it approves, under that entry's lock. No arm reads the entry the revision answers, so the state outlives that entry's delete: an approval stays closed, with its line linking nothing (ADR-040 § A Revision Outlives the Entry It Answers). The Progress control narrows to "To do" or "Turned in" (a closed revision is under All only), and the pending revisions and the Waiting view read the same rule — SEARCH_ARCHITECTURE § Revised exercises on `/search`
- `revision_number` auto-determined per-(exercise, student): `max(existing for the pair) + 1` — never a global per-exercise count, never `len + 1` (duplicate ordinals after deletions), computed by the one writer, the atomic `create_report_and_revised_exercise` Cypher
- `feedback_points: tuple[FeedbackPoint, ...]` — typed feedback using `FeedbackCategory` enum (ACCURACY, COMPLETENESS, DEPTH, CLARITY, APPLICATION, METHODOLOGY) + free-text detail. Enables pattern tracking across submissions.
- `expected_modality` and `submission_uid` resolved by the write from the original exercise and the entry — the teacher doesn't provide these
- `parent_entity_uid` set to `report_uid` at creation — the EntryReport is the direct derivation parent. Makes the chain navigable via Python model: no graph query needed to answer "which report prompted this revision?" The `RESPONDS_TO_REPORT` graph edge and `parent_entity_uid` carry the same information.

**Services:**
```python
services.revised_exercises              # RevisedExerciseService — reads + chain queries (writes nothing)
```

**Backend:**
```python
# RevisedExerciseBackend — reads only
await backend.get_revision_chain(exercise_uid, teacher_uid, student_uid=None)
# ^ Classroom-scoped (teacher's active groups only);
#   out-of-classroom reads return an empty chain, identical to a missing exercise.
#   One student's chain is read from the student (the classroom once, then his revisions);
#   the whole exercise's chain reads the exercise's revisions
await backend.list_for_student(student_uid, teacher_uid=None)
await backend.get_revision_standing(uid)
# ^ The revision page's second read, after the audience read admitted its reader (and the report
#   page's, for the revision sent with the report, after the report's owner read): the state and
#   the entry it rests on (build_revision_standing), the exercise's title or last title, the
#   successor sent on that entry, whether the exchange opens for each reader, the owner's role
# Its faceted search (the /search Type) also matches the revised exercise's title
# (_faceted_text_match) and reads each row's facts for the card in the same statement
# (_faceted_row_facts: revision_state, owner_name, addressee_name)

# EntryReportBackend — the one revision write (the review page)
await entry_report_backend.create_report_and_revised_exercise(params, re_entity)
# Single Cypher: creates EntryReport + RevisedExercise + all relationships, all or none,
# with the entry's status read under its write lock, only when the entry
# FULFILLS the exercise and the exercise names the author (REVIEWED_BY)
# Used by TeacherReviewService.request_revision()
```

**Graph pattern:**
```cypher
(teacher:User)-[:OWNS]->(re:Entity:RevisedExercise {
    original_exercise_uid: '...',
    report_uid: '...',              // domain-specific field
    parent_entity_uid: '...',       // = report_uid — derivation chain mirror
    submission_uid: '...',
    student_uid: '...',
    revision_number: 2,
    feedback_points: '[{"category":"depth","detail":"..."}]'
})
(re)-[:RESPONDS_TO_REPORT]->(report:Entity:EntryReport)
(re)-[:REVISES_EXERCISE]->(exercise:Entity:Exercise)
(entry:Entity:UserEntry)-[:FULFILLS_EXERCISE]->(exercise)        // root anchor — always
(entry:Entity:UserEntry)-[:FULFILLS_REVISED_EXERCISE]->(re)     // revision pointer
```

**Event:** `RevisedExerciseCreated` (`revised_exercise.created`) — published on creation,
enables student notification and learning loop progression tracking.

**Access control:**
- **Create:** only `TeacherReviewService.request_revision()`, from the review page (ADR-091 N2,
  N7, N8). The entry must ask this teacher for feedback (`SUBMITTED_TO_GROUP` an active group the
  teacher owns, or `SUBMITTED_TO_TEACHER` the teacher, ADR-088 §2, §9) — otherwise one 404 — and
  its exercise, read from the gated detail, must name this teacher (`REVIEWED_BY`); work with no
  exercise, or another teacher's exercise, is refused with `revision_refusal`'s sentence, the one
  the review page shows in place of the form. The write statement re-decides both.
- **No CRUD routes:** nothing creates, edits or deletes a revision through
  `/api/revised-exercises` (N2); the routes there are reads.
- **List for student (teacher route):** `list_for_student(student_uid, teacher_uid=)` scopes
  results to revisions owned by the requesting teacher, preventing cross-teacher leakage. It
  reads the student's revisions (a seek on `RevisedExercise(student_uid)`) and keeps those the
  teacher owns, never everything the teacher owns; no page calls its route
  (`GET /api/revised-exercises/for-student`).
- **Student access:** a revision is addressed to its student by `student_uid`, and its search
  and by-uid read answer its owner and its addressee (`SearchVisibility.OWNER_OR_ADDRESSEE`,
  ADR-085 §2). The write also creates a `SHARES_WITH {role: 'student'}` from the student to the
  RevisedExercise (the one SHARES_WITH the learning loop writes); no read consults it. Students
  discover revisions through:
  - the GradeBook exchange line and its bell (`revised_exercise_created`); the Shared page lists
    user entries and form submissions only (Submit & Share arc R3)
  - `GET /api/revised-exercises/my-revisions` (student_uid match)
  - `GET /api/revised-exercises/view?uid=` and `/revised-exercises/detail` (through
    `get_visible_to_user`: owner or addressee; absent and not-yours are one 404)
  - `/search` by Type ("Revised exercises"), which the GradeBook's "Your revisions" and the
    revision page's "All your revisions →" open; `POST /api/search/unified` answers them too
    (no page calls it)
  - Daily planning: `get_ready_to_work_on_today()` surfaces them at Priority 2.3 via
    `context.pending_revised_exercises` (populated from `SUBMISSION_STATS_QUERY`, fetched beside the MEGA-QUERY:
    the revisions still to do under `build_revision_state`, newest first, at most five)

  Each of these reads finds the student's revisions by a seek on the schema manager's
  `RevisedExercise(student_uid)` index, and the revision page's newer-revision lookup and the
  queue's *Waiting for resubmit* view by one on `RevisedExercise(submission_uid)`; the exchange
  thread reaches revisions from its own reports. None reads every revision on the platform.

**Student-facing UI (GradeBook 3→1, feedback-loop UX arc 2 C1):**

Revisions surface on the GradeBook exchange lines (`/gradebook` — a
`revision_requested` latest entry renders the line's "Revision requested"
status) and inside the `/exchange` thread, where a revision request item is
labelled with `EntityType.REVISED_EXERCISE.get_display_name()` ("Revision
request" — the enum is the one source of that label; the entity name stays
`RevisedExercise`); there is no `/revised-exercises` list page. The surfaces:
- `GET /revised-exercises/detail?uid=` — the revision for its two readers, `render_revised_exercise_detail()`: headed by the exercise (its last title and "Exercise removed" once removed), the state in the `/search` card's words (`REVISION_BADGE`; no state badge once the exercise is removed) and a line linking what it rests on (`get_revision_standing`, composing `build_revision_standing`), the newer revision sent on that turn-in, feedback points, instructions; the student's turn-in by state ("Submit Revision" to do, "Turn in again" turned in, none closed / superseded by a newer revision / exercise removed) and the report; the teacher neither, under the Teaching sidebar; back to the exchange

Routes in `adapters/inbound/revised_exercises_ui.py`. Renderer in `ui/learning_loop/revised_exercise.py`.
The detail page links the student to `/submissions/submit?exercise_uid={re_uid}` while the revision
takes a turn-in — triggering the two-path Cypher for `FULFILLS_REVISED_EXERCISE`. The turn-in door
admits exactly that: the turn-in statement decides the page's own rule under the root exercise's
turn-in lock (`build_turn_in_refusal`) and refuses the student a revision whose exercise is removed,
on which a newer revision was sent, or which is closed, at 422 in her words (`TurnInRefusal.student_words`,
named for the pages in `core/models/exercises/revision_turn_in.py`); the Submit page draws the same refusal in place of its
form. Only the student a revision is addressed to answers it: the claim check refuses the teacher
who sent it (403), and the Submit page tells her so. ADR-040 § Turning In Against a Revision. The EntryReport detail at `/entry-reports/detail?uid=` carries the revision sent
with the report as a box — its state badge, the revision page's lines and the same turn-in, from
the one decision both pages call (`student_turn_in`) — reading the revision page's standing read
after the report's owner read, which reaches the revision through its `RESPONDS_TO_REPORT` edge.

**Loop role:** RevisedExercise is the *refinement* — it bridges feedback back into a
new exercise, closing the revision cycle explicitly rather than implicitly.

---

## Why `RevisedExercise` Is Object-Language (Not a Naming Drift)

`RevisedExercise` occasionally raises the question "is this process-language?" — it isn't.
"Revised" here is a past-participle acting as an adjective, and the name reads as "a revised
exercise" (a kind of thing), parallel to `FrozenDataclass`, `CompiledQuery`,
`DerivedAttribute`. The process verb would be `RevisingExercise` or `ExerciseRevision(act of)`
— neither of which is what SKUEL means.

RevisedExercise stays a distinct EntityType (not collapsed into `Exercise` with a kind field)
because it differs from `Exercise` on five structural axes:

- **Hierarchy:** `Entity → UserOwnedEntity → RevisedExercise` vs. `Entity → Curriculum → Exercise`
- **Ownership:** `user_uid = teacher_uid` vs. no owner at all (curriculum, ADR-091 S2)
- **Targeting:** individual `student_uid` vs. every learner on the PathSteps that list it (`HAS_EXERCISE`)
- **ContentOrigin:** `USER_CREATED` vs. `CURRICULUM`
- **Feedback typing:** `tuple[FeedbackPoint, ...]` with `FeedbackCategory` enum vs. plain `instructions` text

The verb lives on the edge: `(RevisedExercise)-[:REVISES_EXERCISE]->(Exercise)`. Type name =
noun; edge name = verb; variant = enum field. Applied throughout the loop: `UserEntry` uses
`pipeline: Pipeline` to distinguish what would once have been three separate types (ADR-054),
and `EntryReport` uses `processor_type: ReportSource` + `assessment_outcome:
AssessmentOutcome` to cover both initial and revision cycles without spawning a
`RevisedEntryReport` type.

**See:** [`/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md § Naming Convention`](/docs/architecture/ENTITY_TYPE_ARCHITECTURE.md#naming-convention) for the rule, the two-part test, and additional worked examples. ADR-054 is the reference for the `UserEntry` collapse rationale.

---

## The Binding Graph Relationships

| Relationship | Connects | Purpose |
|---|---|---|
| `REQUIRES_KNOWLEDGE` | `Exercise` → `Ku` | Exercise is grounded in this knowledge |
| `REVIEWED_BY` | `Exercise` → `User` | The teacher the exercise's vault file names; feedback requests on it go there (ADR-091 S3) |
| `MEMBER_OF` | `User` → `Group` | Student enrolled in a group (auto-created on PathStep IN_PROGRESS via `PathStepEnrolled` event → admin default group) |
| `FULFILLS_EXERCISE` | `UserEntry` → `Exercise` (root) | Always anchors to the original Exercise, across all revision iterations |
| `FULFILLS_REVISED_EXERCISE` | `UserEntry` → `RevisedExercise` | Created alongside FULFILLS_EXERCISE for revision-cycle submissions only |
| `SHARES_WITH` | `User` → `RevisedExercise` | Auto-share revision to student on creation |
| `REPORT_FOR` | `EntryReport` → `UserEntry` | Report evaluates this specific artifact |
| `RESPONDS_TO_REPORT` | `RevisedExercise` → `EntryReport` | Revision addresses this report |
| `REVISES_EXERCISE` | `RevisedExercise` → `Exercise` | Revision of this original exercise |

**RelationshipName enum locations:**
```python
from core.models.relationship_names import RelationshipName

RelationshipName.REQUIRES_KNOWLEDGE      # Exercise → Ku
RelationshipName.SHARED_WITH_GROUP       # Exercise/PathStep/LearningPath → Group (ADR-053)
RelationshipName.FULFILLS_EXERCISE          # UserEntry → root Exercise (always)
RelationshipName.FULFILLS_REVISED_EXERCISE  # UserEntry → RevisedExercise (revision-cycle only)
RelationshipName.REPORT_FOR              # EntryReport → UserEntry
RelationshipName.SHARES_WITH             # User → RevisedExercise (auto-share to student)
RelationshipName.SUBMITTED_TO_GROUP      # UserEntry → Group (the feedback request — teachers who OWN the group, ADR-088 §2)
RelationshipName.SUBMITTED_TO_TEACHER    # UserEntry → User (the feedback request to one teacher — the exercise's teacher, ADR-088 §9, ADR-091 S3)
RelationshipName.REVIEWED_BY             # Exercise → User (the teacher its vault file names — never OWNS, ADR-091 S3)
RelationshipName.SHARED_WITH_GROUP       # UserEntry → Group (a share — every member; never queues)
RelationshipName.RESPONDS_TO_REPORT     # RevisedExercise → EntryReport
RelationshipName.REVISES_EXERCISE        # RevisedExercise → Exercise
```

---

## Service Architecture Summary

| Phase | Service | Protocol | Backend | Key Methods |
|-------|---------|----------|---------|-------------|
| **Substrate: PathStep** | `PsService` (concrete facade) | `PsOperations` (the backend port) | `PsBackend` | reads (the vault writes every PathStep and its `USES_KU` / `ORGANIZES` edges, ADR-091), learning state (VIEWED/IN_PROGRESS/MASTERED), `get_organized_children` / `find_organizers` |
| **Phase 1: Exercise** | `ExerciseService` | `ExerciseOperations` | `ExerciseBackend` | reads only (the vault writes exercises, ADR-091 S4): `get_exercise_for_user`, `get_exercise_for_submission`, `get_student_exercises_with_status`, `get_required_knowledge_for_user`, `get_exercises_for_curriculum` |
| **RevisedExercise** | `RevisedExerciseService` | `RevisedExerciseOperations` (reads only — every consumer holds it) | `RevisedExerciseBackend` | `get`, `get_revision_standing`, `list_for_student`, `get_revision_chain`; written only by `TeacherReviewService.request_revision` |
| **UserEntry** | `UserEntryService` (concrete facade — routes inject the class, no route-facing protocol) | backend port `UserEntryOperations` | `UserEntryBackend` | `create_entry`, `get_entry`, `list_for_user`, `update_processed_content`, `delete_entry` (sharing via `UnifiedSharingService`, not the backend) |
| **UserEntry processing** | `UserEntryProcessingService` | `UserEntryProcessingOperations` | — (dispatches; updates via `UserEntryService`) | `process(entry)` — pipeline dispatch by the stored `Pipeline` (TRANSCRIBE / LLM_SUMMARY / TRANSCRIBE_AND_STRUCTURE / EXTRACT_ACTIVITIES; the rest are stored as-is) |
| **Submission report** | `EntryReportService` (AI) + `TeacherReviewService` (HUMAN writes) | `EntryReportOperations` (service, AI + reads) + `EntryReportBackendOperations` (backend); `TeacherReviewOperations` (teacher writes) — three protocols, NOT a single-class union | `EntryReportBackend` (typed reads + report-node creation via `create_report_node` — student `OWNS` is the visibility anchor, written atomically with the report node) + `UserEntryBackend` (authority check) | `EntryReportService`: `admit_report` (owner, or a teacher the entry was submitted to — pinned to the fulfilled exercise) → `AdmittedReport`, `generate_report(admitted)` (via `UnifiedLLMCaller`), `get_for_user` (the owner read behind `/entry-reports/detail`, ADR-088 §3: the report, its author's name, the entry it answers and the revision sent with it, `EntryReportForOwner`), `list_for_submission` → typed `list[EntryReport]` (both sources). `TeacherReviewService`: `submit_report` (HUMAN feedback, `REPORT_FOR`-anchored). Writes land as `:Entity:EntryReport` dual-label; reads discriminate AI vs teacher via `processor_type` on the typed model — no TypedDict projection |
| **Journals (outside the loop)** | `JournalService` (`core/services/journal/`) | — | — (zero-persistence file/audio door, ADR-073) | Discussion (`/journals/start`) and DNWF file/audio processing (`/journals/upload` → `je_out/`); see the journals skill |
| **Learning Loop Intelligence (write)** | `LearningLoopEventHandlerService` | — | `UserEntryBackend` (port `UserEntryOperations`) | `handle_submission_created` (iteration tracking), `handle_report_submitted` (feedback turnaround EMA), `handle_submission_approved` (mastery velocity) |
| **Learning Loop Intelligence (read)** | `LearningLoopQueryService` | — | `UserEntryBackend` (port `UserEntryOperations`) | `get_submissions_for_path_step(user_uid, ps_uid, per_exercise=QueryLimit.SMALL, limit=QueryLimit.COMPREHENSIVE)` — the learner's turn-ins on the step's exercises with their reports, at most `per_exercise` per exercise, bounded by `limit` (default 100), entity_type filter parameterized via `EntityType.USER_ENTRY.value`. New learning-loop reads land here, not on a separate search service |
| **Teacher review** | `TeacherReviewService` | `TeacherReviewOperations` | `UserEntryBackend` + `EntryReportBackend` + `ExerciseBackend` + `GroupBackend` | **Review actions:** `get_review_queue`, `get_submission_detail`, `submit_report` (file upload → `processed_content` + `report_file_path`), `request_revision` (instructions + feedback points; the exercise's named teacher only, the exercise read from the gated detail), `approve_report`, `get_report_file_path` · **Exercise view:** `get_exercises_with_submission_counts`, `get_submissions_for_exercise` · **Student view:** `get_students_summary` (students owning a `teacher_review` UserEntry `SUBMITTED_TO_GROUP` an active group the teacher owns — no PathStep enrollment required), `get_student_submissions`, `get_review_queue_for_student_entries` (the queue's rows for the entries that list holds — the student page's Needs Review and Revision Requested) · **Dashboard:** `get_dashboard_stats`, `get_teacher_groups_with_stats`, `get_group_detail` · **Report listing:** `EntryReportService.list_for_submission()` is the typed report read — there is no `get_report_history` |
| **Activity Report (auto/LLM)** | `ProgressReportGenerator` | `ProgressReportOperations` | `UserContextBuilder` | `generate` |
| **Activity Report (human)** | `ActivityReportService` | `ActivityReportOperations` | `ActivityReportBackend` + `UserContextBuilder` | `create_snapshot`, `submit_report`, `persist`, `get_history`, `annotate` |

**Protocols location:** `core/ports/report_protocols.py` (report + teacher review + review queue + report relationships, both service- and backend-level), `core/ports/user_entry_protocols.py` (the 5 mixin-facing `UserEntry*Operations` slices + the composite `UserEntryOperations` backend port + `UserEntryProcessingOperations`; there is no `submission_protocols.py`), `core/ports/group_protocols.py` (group CRUD only)

---

## API Routes Per Phase

| Phase | Route | Method | Who |
|-------|-------|--------|-----|
| **PS exercises (HTMX)** | `/learning-loop/ps/{ps_uid}/exercises` | GET | Student |
| **PS submissions + feedback (HTMX)** | `/learning-loop/ps/{ps_uid}/submissions-and-feedback` | GET | Student |
| **PS embedded forms (HTMX, staged — no page loads it)** | `/learning-loop/ps/{ps_uid}/forms` | GET | Student |
| **PS embedded form submit (HTMX, staged)** | `/learning-loop/ps/{ps_uid}/forms/{template_uid}/submit` | POST | Student |
| **Student assignments** | `/library/exercises` | GET | Student — `get_student_exercises_with_status` (the exercises of the steps the learner is on) |
| **Exercise page** | `/exercises/get?uid=` (+ `/exercises/get/content`) | GET | Authenticated — the learner's read; exercises have no in-app authoring pages (ADR-091 S4) |
| **Submission (the Submit page)** | `/submissions/submit` | GET | Student |
| **Submission (turn-in API)** | `/api/user-entries/upload` | POST | Student — the exercise turn-in door; `create_entry()` is the one convergence point (ADR-054) |
| **Submission (API)** | `/api/user-entries` (list GET / create POST), `/api/user-entries/get?uid=`, `/api/user-entries/form`, `/api/user-entries/process`, `/api/user-entries/delete` | GET/POST | Student (owner) |
| **Submission detail** | `/gradebook/{uid}` | GET | Student (owner) — exercise + reports render on the page; an entry on a grounded pipeline shows its knowledge chips (`EntryKnowledgeChips`, owner only) |
| **Shared** | `/profile/shared` (+ `/profile/shared/list-fragment`) | GET | Any user — *Shared with you* (what the share links name the viewer for) + *Your wall* (what they shared, with Stop sharing) |
| **Share / Stop sharing** | `/api/user-entries/{uid}/share`, `/api/user-entries/{uid}/unshare`, `/gradebook/{uid}/share-panel` | POST / POST / GET | Owner — the Share panel (`group:` / `user:` values) and the wall's × — `?preselect=reviewers` on the panel load (the GradeBook nudge) checks the groups the entry was submitted to for feedback |
| **GradeBook** | `/gradebook` | GET | Student |
| **GradeBook lines (HTMX)** | `/gradebook/lines?status=&source=` | GET | Student |
| **Teacher review** | `/api/teaching/review-queue` | GET | Teacher |
| **Teacher review** | `/api/teaching/review/{uid}` | GET | Teacher |
| **Teacher review** | `/api/teaching/review/{uid}/report` | POST | Teacher |
| **Teacher review** | `/api/teaching/review/{uid}/revision` | POST | Teacher |
| **Teacher review** | `/api/teaching/review/{uid}/approve` | POST | Teacher |
| **Teacher review (pages)** | `/teaching/queue`, `/teaching/review/{uid}` | GET | Teacher |
| **Teacher report file** | `/api/reports/{report_uid}/download` | GET | Teacher |
| **Teacher exercises** | `/api/teaching/exercises` | GET | Teacher |
| **Teacher exercises** | `/api/teaching/exercises/{uid}/submissions` | GET | Teacher |
| **Teacher students** | `/api/teaching/students` | GET | Teacher |
| **Teacher students** | `/api/teaching/students/{uid}/submissions` | GET | Teacher |
| **Teacher groups** | `/api/teaching/groups` | GET | Teacher |
| **Teacher groups** | `/api/teaching/groups/{uid}` | GET | Teacher |
| **Teacher forms** | `/teaching/forms` (`?q=` searches titles and instructions) | GET | Teacher |
| **Teacher forms** | `/teaching/forms/list-fragment?q=` — the list's content, for the search box | GET | Teacher |
| **Teacher forms** | `/teaching/forms/detail?uid=` | GET | Teacher |
| **Teacher forms** | `/teaching/forms/submission?uid=` | GET | Teacher |
| **Notifications** | `/notifications` (+ `POST /notifications/{notification_uid}/read`, `POST /notifications/read-all`) | GET/POST | User |
| **Activity report (request)** | `/submit-activity-report` | GET | User — the request form, and the personal-review card |
| **Activity review (request)** | `/api/activity-reviews/request` | POST | User — ask an admin for a review; one pending request per learner |
| **Activity report (generate)** | `/api/reports/progress/generate` | POST | User — answers the form with a fragment; cooldown refusals render inline |
| **Activity report (regenerate)** | `/activity-reports/for` | POST | User — mints one calendar period's report |
| **Activity report (read)** | `/activity-reports/detail?uid=` (+ `/activity-reports/detail/content`), `/reports/progress-list`, `/activity-reports/md?uid=` | GET | User (owner) — the list surface is the GradeBook's "Activity reports" group |
| **Annotation** | `/api/activity-reports/annotate` | POST | User |
| **Activity review (admin)** | `/activity-review/queue`, `/activity-review/new`, `/activity-review/snapshot-fragment` | GET | Admin — HTMX pages, no JSON API |
| **Activity review (admin)** | `/activity-review/submit-feedback` | POST | Admin |
| **Exercise report detail** | `/entry-reports/detail?uid=` | GET | Student (owner) |
| **Revised exercises (detail)** | `/revised-exercises/detail?uid=` | GET | Its addressee (the student) or its owner (the teacher) |
| **Revised exercises (API)** | `/api/revised-exercises/my-revisions` | GET | Student |
| **Revised exercises (API)** | `/api/revised-exercises/view?uid=` | GET | Its owner (the teacher) or its addressee (the student) |

---

## Code Walkthrough

### Curriculum Track (artifact-based)

```
1. Content-vault ingestion (admin "Sync content vault")    → core/services/ingestion/
   Kus, PathSteps and Exercises (each naming its teacher) enter the graph
       ↓
1b. Student browses /explore, clicks a PathStep card        → ui/explore/cards.py
    GET /explore/ps/{uid} renders the learning-loop anchor  → adapters/inbound/learning_loop_routes.py
    HTMX fragments load exercises and submissions+feedback via
      /learning-loop/ps/{ps_uid}/{exercises,submissions-and-feedback} → ui/learning_loop/
    (Learning state: NONE → VIEWED → IN_PROGRESS → MASTERED)
       ↓
2. Student submits file (POST /api/user-entries/upload)
   → UserEntryService.create_entry()              → core/services/user_entry/user_entry_service.py
   Creates :Entity:UserEntry (entity_type='user_entry', pipeline=TEACHER_REVIEW), status SUBMITTED
   (Non-TEACHER_REVIEW pipelines are created ACTIVE and move to COMPLETED/FAILED via
    UserEntryProcessingService — no PROCESSING state is persisted; journal uploads
    create no UserEntry at all)
       ↓
3. FULFILLS_EXERCISE relationship created (always → root Exercise)
   FULFILLS_REVISED_EXERCISE also created when submitting against a RevisedExercise
   revision stamped on the FULFILLS_EXERCISE edge and, as the snapshot
   turn_in_revision, on the node; an untitled turn-in is titled
   "<root title> v<N>" in the same statement, a typed title is kept.
   UserEntryExerciseLinker (UserEntryCreated → exercise_handler) then only
   checks a revision's addressed student — it writes nothing
       ↓
4. TeacherReviewService.get_review_queue()          → core/services/report/teacher_review_service.py
   Teacher sees the teacher_review entries that ask them — SUBMITTED_TO_GROUP an
   active group they own, or SUBMITTED_TO_TEACHER them (UserEntryBackend.get_review_queue_by_groups)
       ↓
5. TeacherReviewService.submit_report()             → core/services/report/teacher_review_service.py
   Creates EntryReport with ReportSource.HUMAN
   OR EntryReportService.generate_report()     → core/services/report/entry_report_service.py
   Creates EntryReport with ReportSource.LLM (via Exercise instructions)
       ↓
6. Student sees feedback, optionally resubmits (revision cycle)
```

### Activity Track (aggregate-based)

```
1. User activity across 6 Activity Domains + curriculum progress
   Tasks, Goals, Habits, Events, Choices, Principles + KU mastery, LP progress, PS progress
       ↓
2. UserContextBuilder.build_rich()                  → core/services/user/user_context_builder.py
   MEGA-QUERY fetches all domain data; submission_stats arrives from SUBMISSION_STATS_QUERY beside it
       ↓
3. ProgressReportGenerator.generate()               → core/services/report/progress_report_generator.py
   Uses context.entities_rich + LLM (or programmatic fallback)
   Prompt template: core/prompts/templates/activity_feedback.md
       ↓
4. ActivityReportService.persist()                  → core/services/report/activity_report_service.py
   All write paths converge here; creates ActivityReport node in Neo4j
       ↓
5. Latest report flows back into UserContext via MEGA-QUERY
   context.latest_activity_report_uid, context.latest_activity_report_content
   User can annotate (context.latest_activity_report_user_annotation)
   Annotation feeds back into next report's LLM prompt
```
