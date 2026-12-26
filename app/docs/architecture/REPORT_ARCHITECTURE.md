---
title: Report Architecture
updated: 2026-12-26
status: current
category: architecture
version: 3.2.0
tags:
- report
- activity_report
- entry_report
- activity_domains
- submissions
- exercise
related:
- LEARNING_LOOP_ARCHITECTURE.md
- ADR-038-content-sharing-model.md
- ADR-040-teacher-exercise-workflow.md
related_skills:
- learning-loop
---
# Report Architecture

> "The student submits, the system responds, the teacher refines."

SKUEL's report system is a unified response infrastructure covering three distinct entry points:

1. **Curriculum work** — a student submits against an Exercise; teacher or AI responds (`EntryReport`, shared with the student).
2. **Activity Domains** — a user's Tasks, Goals, Habits, Events, Choices, and Principles; AI or admin responds (`ActivityReport`).
3. **Journal reflections** (ADR-069) — a user requests an LLM reflective response to their own journal-chain entry; produces a **PRIVATE, self-owned** `EntryReport` (`ReportSource.LLM`, `author_uid=null`, no `SHARES_WITH` grant, no entry status transition). See `EntryReportService.generate_entry_response`.

All paths produce report entities. The `EntityType`, `ReportSource`, and `visibility` fields discriminate them.

---
## Related Skills

For implementation guidance, see:
- [@learning-loop](../../.claude/skills/learning-loop/SKILL.md)

## The EntityTypes

| EntityType | Who Creates | Purpose | Discriminator |
|------------|-------------|---------|---------------|
| `USER_ENTRY` | Student uploads file / fills form | Raw student work (audio, text, images, structured form) — the curriculum turn-in | `pipeline` (e.g. `teacher_review`) |
| `ENTRY_REPORT` | Teacher **or** AI | Assessment with `subject_uid` pointing to a submission | `processor_type`: `HUMAN` (teacher) or `LLM` (AI) |
| `ACTIVITY_REPORT` | System **or** Admin | Activity-level feedback (not tied to artifact) | `processor_type`: `AUTOMATIC`, `LLM`, or `HUMAN` |

There is **no** `EXERCISE_SUBMISSION` EntityType — ADR-054 collapsed it (with `JE_INPUT` / `JE_OUTPUT`) into the single `USER_ENTRY` type, discriminated by its `pipeline` field rather than by entity_type.

**Hierarchy:**
- `UserEntry` extends `UserOwnedEntity` — file/processing fields
- `EntryReport` extends `UserOwnedEntity` — report fields only (no file/processing fields, unlike `UserEntry`)
- `ActivityReport` extends `UserOwnedEntity` directly — no file fields, responds to aggregate activity patterns

**Note:** Journaling is a `Pipeline` (`TRANSCRIBE_AND_STRUCTURE`), not a separate domain — the former `JE_INPUT` / `JE_OUTPUT` types were collapsed into `USER_ENTRY` alongside `EXERCISE_SUBMISSION` (ADR-054). See [ENTITY_TYPE_ARCHITECTURE.md](ENTITY_TYPE_ARCHITECTURE.md).

**Deleted EntityTypes / aliases:** `EXERCISE_SUBMISSION`, `JE_INPUT`, and `JE_OUTPUT` are gone from `EntityType`; their legacy string values still *parse* via `from_string()` but redirect to `USER_ENTRY` (not to any standalone type). The old `SUBMISSION_REPORT` / `JOURNAL_SUBMISSION` strings are not in the alias map, so `from_string()` returns `None` for them — assessment now produces an `ENTRY_REPORT`.

> **Canonical discriminator — match the `:UserEntry` label, not `entity_type`.** The write path guarantees `entity_type = 'user_entry'` (the leaf default on `UserEntry`; a mismatch raises — G6) and the migration relabelled every historical node `:UserEntry` with `entity_type = 'user_entry'`. A curriculum turn-in is identified by the `:UserEntry` label plus either its `pipeline` (`teacher_review`) or a `FULFILLS_EXERCISE` edge — **never** by a distinct entity_type. Read queries for turn-ins (teacher review, assessment, ZPD submission scores, cross-domain, group counts, learning-loop chains) now match `(:Entity:UserEntry)` accordingly; `user_context_queries.py` is migration-aware (counts `entity_type = 'user_entry'` by `pipeline`). The two remaining `entity_type = 'exercise_submission'` / `'je_input'` filters — journal-processing context (`_user_entry_content_mixin.py`) and ZPD journal-engagement (`zpd_backend.py`) — are journal-semantics sites pending a separate decision on journal-entry identity (ADR-054 dropped journal→KU extraction). This doc never depicts a `:UserEntry {entity_type: 'exercise_submission'}` node.

---

## Naming Rationale

**SUBMISSION** (not "assignment") because:
- "Assignment" is what a **teacher gives** — that's an `Exercise`
- "Submission" is what a **student uploads** — file content going through a processing pipeline
- Backed by the unified content service `UserEntryService` (ADR-054 consolidation; backend port `UserEntryOperations`) — a turned-in `UserEntry` *is* the submission
- Matches route language: `/submissions/submit` (UI), `/api/submissions/*` (HTMX preview endpoints)

---

## The Exercise (Curriculum Directive)

An `Exercise` is the teacher's directive — instructions for what students should produce.

```
Exercise (a content-vault file, ADR-091 S4)
    |
    +-- instructions: str                # What to do (LLM prompt for AI feedback)
    +-- teacher (REVIEWED_BY)            # Who reviews the work (ADR-091 S3)
    +-- due_date: date | None            # When it's due
    +-- model: str                       # Which LLM to use for AI feedback
    +-- expected_modality: SubmissionModality  # FILE_UPLOAD or STRUCTURED_FORM
    +-- form_schema: tuple[dict, ...] | None  # Inline form definition (sets STRUCTURED_FORM)
```

**One door:** authored and edited only in the content vault, owned by no user, hanging
from the PathSteps that list it (`HAS_EXERCISE`); `CURRICULUM` is its one scope.

**Two modalities** (typed by `SubmissionModality` enum):
- `FILE_UPLOAD` — student uploads a file; `expected_modality` auto-derived when `form_schema` is None
- `STRUCTURED_FORM` — student fills inline form; auto-derived when `form_schema` is present

---

## Curriculum Submission Pipeline

```
1. The exercise's vault file enters through the content-vault sync, naming its teacher
       |
       v
2. Student submits → UserEntryService.create_entry() (via /submit ingestion, ADR-054)
       |             Creates a :UserEntry node — status SUBMITTED for the
       |             teacher_review pipeline, else ACTIVE
       v
3. Processing is a separate, explicit step:
       POST /api/user-entries/process → UserEntryProcessingService.process()
       dispatches on entry.pipeline (a per-run override is refused, 422, on an
       entry sent for review — stored pipeline teacher_review):
         TRANSCRIBE               → Deepgram audio → transcript
         LLM_SUMMARY              → LLM summarization
         TRANSCRIBE_AND_STRUCTURE → transcribe + LLM structuring (2nd UserEntry)
         EXTRACT_ACTIVITIES       → DSL parse → real entities (ADR-069)
         TEACHER_REVIEW / NONE    → no-op
       |
       v
4. Status: SUBMITTED/ACTIVE → COMPLETED (update_processed_content) or FAILED.
       |   No QUEUED/PROCESSING status is persisted; process() emits a
       |   UserEntryProcessingStarted event only.
       v
5. The feedback request (teacher_review + exercise link): FULFILLS_EXERCISE {revision}
       |   + SUBMITTED_TO_TEACHER to the exercise's teacher — its REVIEWED_BY user
       |     (submit_to_teacher, ADR-091 S3), or SUBMITTED_TO_GROUP to a class the learner
       |     names (teacher:<group_uid>, UnifiedSharingService.submit_to_group)
       v
6. Teacher reviews via the group-based queue → writes ENTRY_REPORT
       |   submit_report:    SUBMITTED/ACTIVE   → COMPLETED          (Cypher guard)
       |   request_revision: SUBMITTED/ACTIVE   → REVISION_REQUESTED (Cypher guard)
       |   approve_report:   REVISION_REQUESTED → COMPLETED          (Cypher guard)
       v
7. Student sees the report, optionally resubmits — a resubmission is a new
       UserEntry (FULFILLS_EXERCISE / FULFILLS_REVISED_EXERCISE stamped with an
       incremented revision); there is no in-place reprocess
```

Each status guard is read by the writing statement itself (`WHERE locked.status IN $allowed_from_statuses`), under the entry's write lock (`lock_entry`, taken at the statement's first write) and from the entry matched again after it, so of two sends at once the second reads what the first committed and is refused as a second send made after it is. No pre-fetch decides it.

### Relationship Graph

```cypher
// The exercise directive
(teacher:User)-[:OWNS]->(exercise:Exercise {scope: "assigned"})
(exercise)-[:SHARED_WITH_GROUP {shared_at, share_version}]->(group:Group)
(student:User)-[:MEMBER_OF]->(group)

// The submission (a UserEntry — entity_type is always 'user_entry', guaranteed by
// UserEntry.__post_init__; the `pipeline` field distinguishes a curriculum turn-in)
(student)-[:OWNS]->(submission:Entity:UserEntry {entity_type: "user_entry", pipeline: "teacher_review"})
(submission)-[:FULFILLS_EXERCISE]->(exercise)

// Teacher discovers entries via the review queue (ADR-040, ADR-088 §2, §9): the entry asks the
// teacher (asks_teacher) — SUBMITTED_TO_GROUP an active Group the teacher OWNS, or
// SUBMITTED_TO_TEACHER the teacher — and pipeline = 'teacher_review'
(submission)-[:SUBMITTED_TO_GROUP]->(group)
(submission)-[:SUBMITTED_TO_TEACHER]->(teacher)

// Teacher report — student owns the report (access ownership); teacher is recorded via author_uid
(student)-[:OWNS]->(report:Entity {entity_type: "entry_report", author_uid: "teacher_uid"})
(report)-[:REPORT_FOR]->(submission)
```

---

## Two Entry Points, One Report Infrastructure

```
Curriculum Work                 Activity Domains
     │                               │
     ▼                               ▼
 USER_ENTRY                     (no artifact —
 (curriculum turn-in)            aggregate over
     │                            time window)
     │                               │
     └───────────┬───────────────────┘
                 │
                 ▼
           [REPORT]
            ├── ENTRY_REPORT    (response to exercise submission)
            └── ACTIVITY_REPORT    (response to activity patterns)
```

---

## Report EntityTypes

### 1. `ENTRY_REPORT` — Response to an Exercise Submission

`ENTRY_REPORT` is created in response to a **specific submitted artifact** (a turned-in `UserEntry` — `entity_type` `'user_entry'`).

| Field | Value |
|-------|-------|
| `entity_type` | `"entry_report"` |
| Inherits | `UserOwnedEntity` — NOT Submission |
| `subject_uid` | UID of the submission being evaluated — **graph-native**, projected from the `REPORT_FOR` edge on read (not stored as a node property) |
| `processor_type` | `HUMAN` or `LLM` |
| `assessment_outcome` | `APPROVED`, `NEEDS_REVISION`, or `AI_EVALUATED` (`AssessmentOutcome` enum) |

**Two sources — same entity type:**

| Source | Service | ReportSource | Trigger |
|--------|---------|---------------|---------|
| Teacher writes feedback | `TeacherReviewService.submit_report()` | `HUMAN` | Teacher reviews submission in queue |
| AI evaluates via Exercise | `EntryReportService.generate_report()` | `LLM` | Exercise has `instructions`; AI generates response |

Both write through `EntryReportBackend.create_report_node`, one statement: the report entity, `OWNS` from the submission's student (who reads it as its owner, with no share link) and `REPORT_FOR`, all or none. The typed read path (`EntryReportService.list_for_submission`) is the authoritative source for report content — there is no submission-side denormalization.

**Graph pattern:**
```cypher
// student always owns the report (access ownership)
(student:User)-[:OWNS]->(report:Entity:EntryReport {entity_type: 'entry_report'})
(report)-[:REPORT_FOR]->(submission:Entity:UserEntry {entity_type: 'user_entry'})
// report creation (create_report_node) matches the submission by uid only — no
// entity_type filter — so REPORT_FOR points at the :UserEntry node as written.
// for HUMAN reports, teacher identity is in report.author_uid (null for LLM reports)
```

---

### 2. `ACTIVITY_REPORT` — Response to Activity Patterns

`ACTIVITY_REPORT` is **not** a response to a specific artifact. It is a response to a user's aggregate activity over a period — a trailing window ending now, or a calendar month / ISO week (`core/utils/report_periods.py` is the vocabulary; the request form offers the current and previous month and ISO week). A calendar-period report generated before its period ends is *partial* and names what its counts cannot say (`metadata["limitations"]`: the task denominator is "open at period end" as far as the stamps can tell). The habit, goal and principle counters read persisted history — `HabitCompletion` rows, `Goal.progress_history` (appended by every progress writer), `Principle.alignment_history` (a self-assessment, a reflection, or a `seeded` entry) — never a latest-only stamp. **Deploy order:** `scripts/migrations/seed_activity_history_2026_09.cypher` runs BEFORE the history-reading code, giving every node that carries a stamp but no history one entry dated at its stamp; run after, the counters would read zero for those nodes until their next write.

| Field | Value |
|-------|-------|
| `entity_type` | `"activity_report"` |
| Inherits | `UserOwnedEntity` **directly** (no file fields) |
| `subject_uid` | UID of the user whose activity was reviewed |
| `processor_type` | `AUTOMATIC`, `LLM`, or `HUMAN` |

**`ActivityReport` has no `Submission` ancestry by design** — it has no file fields (`original_filename`, `file_path`, `file_size`). It is about a user over time, not a submitted artifact.

**Two sources — same entity type:**

| Source | Service | ReportSource | Trigger |
|--------|---------|---------------|---------|
| Generated on request | `ProgressReportGenerator.generate()` | `LLM` (`AUTOMATIC` when the LLM fails and the programmatic fallback writes) | `POST /api/reports/progress/generate` (the request form — where the calendar toolbar's "Report for …" pill lands), `POST /activity-reports/for` (the detail page's "Regenerate" of a calendar-period report) |
| Admin writes feedback | `ActivityReportService.submit_report()` | `HUMAN` | Admin reviews snapshot (`POST /activity-review/submit-feedback`) |

There is no scheduled generation: a report exists because a person asked for one (ADR-069 Decision 3 rows 6–8, as amended, records why).

**The subject owns every report about them** (Submit & Share arc R11): a generated report because they asked for it, an admin-written one because it is feedback on their activity — it lists in their GradeBook and opens on their detail page, and the admin who wrote it is `created_by` (the page shows "From <name>"). An admin-written report writes no share link (ADR-088 §1) and rings the subject's bell through `ActivityReportWritten` (arc R10); the admin has no read-back of it (ADR-042) — the confirmation echoes what was sent and to whom.

Every read that means "the user's own generation" — the cooldown, the period's reusable report, the annotation carry-forward, the period-over-period comparison history, and the latest report the user context reasons over (both statements) — excludes `processor_type = 'human'` (null-safe: `coalesce(processor_type, '') <> 'human'`), so an admin's review never stands in for one. The GradeBook history (`get_history`) keeps both.

**Graph pattern:**
```cypher
(subject:User)-[:OWNS]->(feedback:Entity:ActivityReport {
    entity_type: 'activity_report',
    subject_uid: 'user_student_uid',   // = the owner's uid
    created_by: 'user_admin_uid',      // the admin, on a HUMAN report
    time_period: '7d',
    processor_type: 'human'  // or 'llm' or 'automatic'
})
```

**Key fields:**
```python
@dataclass(frozen=True, kw_only=True)
class ActivityReport(UserOwnedEntity, entity_type=EntityType.ACTIVITY_REPORT):
    processor_type: ReportSource | None = None
    subject_uid: str | None = None        # user whose activity was reviewed — the owner
    created_by: str | None = None         # (Entity) the admin behind a HUMAN report
    time_period: str | None = None        # trailing "7d"…"90d" | calendar "2026-W37" / "2026-09"
    period_start: datetime | None = None
    period_end: datetime | None = None    # fixed for a calendar period, whether or not it has arrived
    data_cutoff: datetime | None = None   # min(generated at, period_end); earlier than period_end = partial
    domains_covered: tuple[str, ...] = () # which activity domains
    depth: str | None = None              # "summary" | "standard" | "detailed"
    processed_content: str | None = None  # LLM output or human-written text (immutable)
    processing_error: str | None = None
    insights_referenced: tuple[str, ...] = ()
    # Annotation fields (user voice alongside AI synthesis)
    user_annotation: str | None = None    # Additive commentary alongside AI synthesis
    user_revision: str | None = None      # User-curated replacement for sharing
    annotation_mode: str | None = None    # "additive" | "revision" | None
    annotation_updated_at: datetime | None = None
```

---

## ReportSource Taxonomy

`ReportSource` discriminates the **source** of feedback, not the entity type:

| ReportSource | Who | Applies To |
|---------------|-----|-----------|
| `HUMAN` | Teacher writes | `ENTRY_REPORT` (teacher assessment) |
| `HUMAN` | Admin writes | `ACTIVITY_REPORT` (activity review) |
| `LLM` | AI via Exercise | `ENTRY_REPORT` (AI assessment of submission) |
| `LLM` | AI on demand | `ACTIVITY_REPORT` (activity summary with LLM insights) |
| `AUTOMATIC` | Scheduled system | `ACTIVITY_REPORT` (periodic progress report) |

---

## Visibility Model

`visibility` is public-or-not (ADR-088 §4); who else may open a report is the share links'
record, never the property's:

| Value | Meaning | Reader |
|-------|---------|--------|
| `PRIVATE` (default) | Not published — the owner reads it (`EntryReportService.get_for_user`) | The owner read |
| `PUBLIC` | Published (portfolio showcase; TEACHER-gated) | None yet |

Every report writer stamps `private`. Only `COMPLETED` entities can be shared (prevents
sharing incomplete/failed work).

---

## Services

**Submission track:**

| Service | Protocol | Responsibility |
|---------|----------|---------------|
| `UserEntryService` | concrete facade (backend port `UserEntryOperations`) | UserEntry creation (`create_entry`), exercise linking, audience resolution |
| `UserEntryProcessingService` | `UserEntryProcessingOperations` | Pipeline dispatcher: reads `entry.pipeline`, routes to transcription / LLM processors |
| `UnifiedSharingService` | `SharingOperations` | Visibility control, SHARES_WITH + SHARED_WITH_GROUP shares, SUBMITTED_TO_GROUP feedback requests |
| `TeacherReviewService` | `TeacherReviewOperations` | Review queue, human feedback, revision requests, approval (delegates to `UserEntryBackend`, `EntryReportBackend`, `ExerciseBackend`, `GroupBackend`). Status transitions decided by the write: each statement reads the entry's status under its write lock (`lock_entry`, ADR-087), so of two sends at once the second is refused — no pre-fetch needed. `request_revision()` creates EntryReport + RevisedExercise in a single Neo4j transaction (all-or-nothing), sent only by the exercise's named teacher on work with an exercise (ADR-091 N7, N8). |

**Report producers:**

| Service | Protocol | Produces | Notes |
|---------|----------|---------|-------|
| `TeacherReviewService` | `TeacherReviewOperations` | `EntryReport` (HUMAN) | Teacher feedback on a submission (`submit_report`, `request_revision`); `REPORT_FOR`-anchored; verifies the entry asks this teacher for feedback. |
| `EntryReportService` | `EntryReportOperations` (service) + `EntryReportBackendOperations` (backend) | `EntryReport` (LLM) | AI evaluation via Exercise instructions (`UnifiedLLMCaller`). Also owns typed report reads: `get_for_user` (the owner read, ADR-088 §3) and `list_for_submission` → `list[EntryReport]` (delegates to `EntryReportBackend`, which returns typed entities via `from_neo4j_node` — no TypedDict projection). Writes produce `:Entity:EntryReport` dual-labeled nodes; reads discriminate AI vs teacher via `EntryReport.processor_type` on the typed model |
| `ProgressReportGenerator` | `ProgressReportOperations` | `ACTIVITY_REPORT` (AUTOMATIC or LLM) | Activity summary; LLM adds qualitative insights |
| `ActivityReportService` | `ActivityReportOperations` | `ACTIVITY_REPORT` (HUMAN or via persist()) | Processor-neutral CRUD; all write paths converge here |
| `ReviewQueueService` | `ReviewQueueOperations` | `ReviewRequest` nodes | User-initiated review queue management |

**Graph intelligence (Level 1 — no LLM):**

| Service | Protocol | Responsibility |
|---------|----------|---------------|
| `ReportRelationshipService` | `ReportRelationshipOperations` | Pending submissions, report summary, learning loop chain traversal (delegates Cypher to `UserEntryBackend`) |

Methods: `get_pending_submissions(user_uid, pipelines=None)` (the daily plan's `awaiting_report` slot reads it with `Pipeline.awaiting_report()`; the journal "Respond" surface with the journal pipelines), `get_report_summary()`, `get_learning_loop_chain(exercise_uid)`, `get_submission_chain(submission_uid)`, `get_exchange_thread()`, `get_student_exchange_summaries()`, `get_entry_review_standing()`. Every method delegates to a named `UserEntryBackend` method (zero inline Cypher). Reached through `UserContextIntelligence.report` and `UserEntryOrchestrator`.

**Protocols:** `core/ports/report_protocols.py`

---

## Where Reports Sit in the 4-Layer Architecture

The 4-phase learning loop is: **Exercise → UserEntry → EntryReport → RevisedExercise**. PathStep is the curriculum anchor, linked via `(PathStep)-[:HAS_EXERCISE]->(Exercise)`.

The first three stages are **leaf domains** — each owns its own Neo4j nodes and fits the standard 4-layer pattern:

```
*Operations protocol → *Backend subclass → *Service facade → sub-services

KuBackend               ← owns ORGANIZES, KU curriculum queries
ExerciseBackend         ← owns curriculum linking Cypher + teacher exercise stats
UserEntryBackend        ← owns UserEntry persistence + group-based teacher review queue Cypher
SharingBackend          ← owns SHARES_WITH / SHARED_WITH_GROUP access control (entity-agnostic, ADR-042)
GroupBackend            ← owns MEMBER_OF, teacher group stats
ActivityReportBackend   ← owns ActivityReport persistence + privacy audit queries
```

Reports split into two structurally different positions:

### ENTRY_REPORT — Leaf Domain

`ENTRY_REPORT` fits the leaf domain model. One submission goes in, one EntryReport node comes out. The generating services operate against a focused backend — the scope is a single artifact and its owner.

```
UserEntry  →  EntryReportService / TeacherReviewService  →  ENTRY_REPORT node
              (one artifact in, one report node out)
```

### ACTIVITY_REPORT — Cross-Domain Aggregator

`ACTIVITY_REPORT` cannot fit the leaf domain model — it reads **across all 6 Activity Domain backends** to produce a synthesis.

```
Tasks + Goals + Habits + Events + Choices + Principles
    ↓ (historical completions, time window)
 ProgressReportGenerator
    ↓ (LLM or programmatic markdown)
ACTIVITY_REPORT node
```

`ProgressReportGenerator` accepts a `UserContextBuilder` (primary data source). The primary data comes from `context_builder.build_rich(user_uid, window=...)` — the MEGA-QUERY with the activity window applied to its six activity sections. Per SKUEL's architecture rule: **domain-specific Cypher belongs on the domain backend; cross-domain aggregation stays in services.** `ProgressReportGenerator` is the cross-domain aggregation service — it sits above the domain backends by design.

`ActivityReportBackend` owns the ActivityReport entity's persistence and privacy audit queries (get_history, annotate, get_annotation, get_admin_snapshots; the privacy summary's shares-granted half is the sharing service's wall read, `get_shared_by_me`). `ProgressReportGenerator` is the cross-domain *aggregation* layer that builds report *content* — the backend handles *storage*. The `build_rich()` result (`context.entities_rich`, `context.knowledge_units_rich`, `context.enrolled_paths_rich`, `context.active_path_steps_rich`) gives the full cross-domain picture in a single Neo4j round-trip.

### Summary

| Report Mode | Structural Position | Why |
|-------------|--------------------|----|
| `ENTRY_REPORT` | Leaf domain — fits 4-layer pattern | One artifact in, one node out; single-domain scope |
| `ACTIVITY_REPORT` | Cross-domain aggregator + `ActivityReportBackend` | Content reads from 6 Activity Domain backends; persistence via `ActivityReportBackend` |

The learning loop does not end at a leaf domain — it fans back out across the user's entire lived activity. That is what makes `ACTIVITY_REPORT` architecturally distinct from the other three stages of the loop.

---

## UI Surfaces

**Curriculum track:**

| Route | Who | What |
|-------|-----|------|
| `/submissions/submit` | Student | The Submit page — upload work for feedback |
| `/submissions/journal` | Student | Journal file-upload UX (Processing → Source → Browse → Process) |
| `/submissions/{uid}` | Owner | View submission, sharing controls |
| `/journals` | Any user | Chat-style journal entry point; `/submissions/journal` is the file-upload alternative |
| `/profile/shared` | Any user | The Shared page — *Shared with you* + *Your wall* (user entries and form submissions; feedback stays in the GradeBook) |
| `/api/teaching/review-queue` | Teacher | Pending submission review queue |
| `/api/teaching/review/{uid}/report` | Teacher | Submit human report on submission |
| `/api/teaching/review/{uid}/approve` | Teacher | Approve submission |

**Activity report track:**

| Route | Who | What |
|-------|-----|------|
| `/gradebook` | User | GradeBook "Activity reports" group — flat list, hidden when empty (arc 2 C1) |
| `/activity-reports/detail` (+`/content`) | User | Report detail with annotation UI |
| `/submit-activity-report` | User | Two cards: generate a machine report now ("Generate now"), or "Ask for a personal review" — the review card shows the learner's pending request in place of the form |
| `/reports/progress-list` | User | HTMX fragment (recent reports on the request form) |
| `POST /api/activity-reviews/request` | User | Ask an admin for a personal review (`ActivityReviewRequest`); one pending request per learner |
| `/activity-review` → `/activity-review/queue` | Admin | Pending review queue (`get_pending_reviews`); the "Activity Reviews" row of the Admin sidebar |
| `/activity-review/new` | Admin | Admin review form; from a queue card it carries the request (period, domains, uid) |
| `/activity-review/snapshot-fragment` | Admin | HTMX domain snapshot fragment; carries the snapshot as the hidden `snapshot_context` field |
| `POST /activity-review/submit-feedback` | Admin | Submit written activity feedback (`ActivityFeedbackSubmitRequest`) |

**Staged, no route yet (PLANNED tier, ADR-069 §3):** the privacy-transparency
audit surface (`ActivityReportService.get_privacy_summary`).

---

## Two Trigger Paths for Activity Review

### Admin-Initiated

```
Admin selects user + time window (GET /activity-review/new)
        ↓
GET /activity-review/snapshot-fragment → ActivityReportService.create_snapshot(...)
        ↓  (calls context_builder.build_rich(user_uid, window=...) — the MEGA-QUERY with activity window)
        ↓  emits ActivitySnapshotAccessed event → audit trail
Admin reads Tasks, Goals, Habits, Events, Choices, Principles summary
        ↓
Admin writes qualitative assessment
        ↓
POST /activity-review/submit-feedback → ActivityReviewOrchestrator.submit_report()
        ↓  (the subject must be a user — else a validation error on subject_uid;
        ↓   a snapshot of another user, or a request no longer pending, is refused too)
        ↓  → ActivityReportService.submit_report() → persist() — all writes converge here
ActivityReport(ReportSource.HUMAN) created in Neo4j, owned by the subject, created_by = admin,
        ↓  the snapshot the admin read in metadata["snapshot"]
        ↓  emits ActivityReportWritten → the subject's bell (activity_report_received)
        ↓  when the review answers a request: (ReviewRequest)-[:ANSWERED_BY]->(ActivityReport),
        ↓  status 'answered' — it leaves the queue
```

### User-Initiated

```
User asks on /submit-activity-report ("Ask for a personal review")
        ↓
POST /api/activity-reviews/request → ReviewQueueService.request_review()
        ↓  one pending request per learner, decided under the user's lock: asking
        ↓  again answers the open request (200) and queues nothing
(User)-[:REQUESTED]->(ReviewRequest {status: 'pending'}) → appears in admin queue
        ↓
Admin views queue: GET /activity-review/queue → ReviewQueueService.get_pending_reviews()
        ↓
"Start Review" opens /activity-review/new with the request → admin-initiated path above,
which closes the request when the review is written
```

---

## LLM Report Generation (`ProgressReportGenerator`)

When `openai_service` is available, the generator:

0. Resolves `time_period` through `core/utils/report_periods.py` — the one vocabulary: a trailing window (`7d`…`90d`, ending now) or a calendar period (`2026-W37` ISO week, `2026-09` month) with a fixed end. An unknown or non-canonical token (`02026-09`, `2026-W7`) is a validation failure, and so is a calendar period that has not started (nothing to count yet); nothing defaults. The generator's mapper and the admin snapshot share one eligibility (`core/services/report/period_eligibility.py`): a closed period lists only what existed by its end, counts a task completed in it or open at its end, and reports no live node state at all — no status, habit streak, goal progress figure, event type or milestone flag, principle strength or alignment (a node's live state is the cutoff's only while the cutoff is now; the counted facts — completed in the period, attended — stay, and the trend split, the milestone count and the recommendations built on live state are then unknown, never zero). The same cutoff rule holds for the current-only analyses: a closed period's report carries no active insights, life-path alignment, ZPD summary or knowledge suggestions — only the domain trends, the cross-domain patterns windowed by the period's dates, and the recommendations built on the trends. A partial report's title ends at its cutoff and says "(partial)", since the recent-report cards and hub previews show nothing else. A calendar period's comparison is with the period immediately before it — the month before a month, the ISO week before a week — through that period's own reusable report, never a report of another kind that ends earlier. The DATA cutoff is `min(now, period_end)`: a report of a period still open is *partial* (`data_cutoff` < `period_end`, `metadata["is_partial"]`), superseded by the final one generated after the period closes; a partial report tells the LLM the period is open ("September 2026 so far (counted through Sep 12, 2026)") and carries no period-over-period comparison — the final report does
1. Calls `context_builder.build_rich(user_uid, window=time_period)` — the MEGA-QUERY selects open entities plus those touched since the period's start (`updated_at`, coerced, applied to the ROW, no upper bound — the mapper's own stamps are the bound); `context.entities_rich` contains all domains (same method used by `ActivityReportService.create_snapshot()`)
2. Cross-references active Insights; reads per-habit `HabitCompletion` counts in [start, cutoff] (`habits_completed` counts habits with at least one persisted completion — never `last_completed`, which every later completion overwrites); `goals_progressed` and `principles_reviewed` read the rows' own `progress_history` / `alignment_history` entries dated in the period the same way
3. Checks cooldown per (user, period): a report for the same `time_period` within the last `ReportTimePeriod.MIN_REPORT_COOLDOWN_MINUTES` (60 min) is a business error rather than an LLM call — except the final report of a closed period whose newest report is partial, which is never blocked by that partial
4. Fetches `user_annotation` from the most recent prior `ActivityReport` (`period_end < current_period_start`) via `_fetch_previous_annotation()`
5. Sends stats as JSON context to LLM via `activity_feedback.md` prompt template; if a prior annotation exists, appends it inside explicit injection-guard boundaries (`--- USER REFLECTION ... --- END USER REFLECTION ---`) with an instruction to treat it as user voice only — not instructions
6. LLM returns qualitative analysis with patterns, trends, recommendations
7. Creates `ActivityReport` with `processed_content = LLM output`, `metadata = raw stats`

**Graceful fallback:** If LLM call fails, falls back to programmatic markdown with `ReportSource.AUTOMATIC` and logs `processing_error`. If no prior annotation exists, the prompt is unchanged.

**Annotation feedback loop:** User annotations flow back into the next report's LLM prompt via `_fetch_previous_annotation()`. The field is also surfaced in `UserContext.latest_activity_report_user_annotation` for API consumers; Askesis's `build_llm_context()` does not read it (ADR-082's intent-selected dump).

**Prompt template:** `core/prompts/templates/activity_feedback.md`

---

## API Routes

| Route | Method | Who | What |
|-------|--------|-----|------|
| `/api/reports/progress/generate` | POST | User | On-demand `ACTIVITY_REPORT` generation — answers the request form's HTMX post with a fragment linking to the new report (a cooldown refusal renders inline) |
| `/activity-reports/for` | POST (CSRF) | User | Mints one calendar period's report — the detail page's "Regenerate": `time_period` token → generate → redirect to the report; sent by htmx, and a cooldown refusal is the period prompt with the reason, swapped in where the form was. A POST htmx did not send is answered with a 303 and no page (the report, or `/submit-activity-report` when refused) |
| `/api/activity-reports/annotate` | POST | User | Save annotation or revision to own report (fragment) |
| `/activity-reports/md?uid=` | GET | User | Download own report as `.md` (owner-scoped; foreign uid → 404) |
| `/api/activity-reviews/request` | POST | User | Ask for a personal review: 201 with the new request, 200 with the open one when one is pending; a period or domain outside the vocabulary is 400. HTMX gets the review card re-rendered |
| `/activity-review/queue`, `/activity-review/new`, `/activity-review/snapshot-fragment` | GET | Admin | The admin review track is HTMX pages, no JSON API (the "Activity report track" table above) |
| `/activity-review/submit-feedback` | POST | Admin | Submit written activity feedback; a refusal renders into the form's status slot at its status (400 / 5xx) |
| `/api/exercises/report` | POST | Owner, or a teacher the entry asks for feedback (`SUBMITTED_TO_GROUP` / `SUBMITTED_TO_TEACHER`, ADR-088 §2, §9) — both pinned to the exercise the entry fulfils (`EntryReportService.admit_report`); per-user FULL tier, ADR-043 | Generate LLM `ENTRY_REPORT` (`REPORT_FOR`) for a submission |
| `/api/teaching/review-queue` | GET | Teacher | Pending submission review queue |
| `/api/teaching/review/{uid}/report` | POST | Teacher | Submit human report on submission |
| `/api/teaching/review/{uid}/approve` | POST | Teacher | Approve submission |
| `/api/journals/batch-transcribe` | POST | Admin | Batch audio → txt (preview or run) — confined to server-configured staging roots (`SKUEL_BATCH_TRANSCRIBE_INPUT_ROOT` → `SKUEL_BATCH_TRANSCRIBE_OUTPUT_ROOT`) |
| `/api/journals/folder-transcribe` | POST | Any user | Batch audio → txt from vault transcription dirs |

---

## Neo4j Schema

```cypher
// ENTRY_REPORT — tied to a specific submission
(:Entity:EntryReport {
    uid, entity_type: 'entry_report',
    user_uid,             // always the student (access ownership — who the report belongs to)
    author_uid,           // teacher UID for HUMAN reports; null for LLM/AI reports
    visibility: 'shared', // stamped by the writer; no read honours it — a report is an owner read (ADR-088 §3)
    processor_type,       // 'human' or 'llm'
    assessment_outcome,   // 'approved', 'needs_revision', or 'ai_evaluated'
    assessment_score,     // 0.0-1.0 when the exercise carries a scoring rubric
    title,                // composed at creation: "{prefix} '{subject}'" — subject = fulfilled exercise's title, else the entry's; never a raw UID (feedback-loop UX arc C3)
    processed_content,    // LLM/teacher-generated feedback body (written by create_report_node as processed_content: $feedback)
    created_at, updated_at
})
// subject_uid is NOT stored as a node property — it is projected from the
// REPORT_FOR edge on read by EntryReportBackend.get / list_for_submission:
//   OPTIONAL MATCH (n)-[:REPORT_FOR]->(sub) RETURN n{.*, subject_uid: sub.uid}
(:Entity:EntryReport)-[:REPORT_FOR]->(:Entity:UserEntry {entity_type: 'user_entry'})
(:Entity:EntryReport)-[:SHARES_WITH]->(:User)  // submission owner — makes content visible to the student

// ACTIVITY_REPORT — tied to a user's activity patterns
(:Entity:ActivityReport {
    uid, entity_type: 'activity_report',
    user_uid,        // owner — always the subject (Submit & Share arc R11)
    subject_uid,     // user whose activity was reviewed
    created_by,      // the admin, on a 'human' report; null otherwise
    processor_type,  // 'human', 'llm', or 'automatic'
    time_period,     // '7d', '14d', '30d', '90d'
    period_start, period_end,
    domains_covered, // list
    depth,           // 'summary', 'standard', 'detailed'
    processed_content,     // immutable AI synthesis or human-written text
    processing_error,
    insights_referenced,
    user_annotation,       // additive commentary (annotation_mode='additive')
    user_revision,         // user-curated replacement (annotation_mode='revision')
    annotation_mode,       // 'additive' | 'revision' | null
    annotation_updated_at,
    created_at, updated_at
})
```

---

## Activity Track Data Flow

End-to-end data flow from user activity to feedback and back into UserContext:

```
User activity (Tasks, Goals, Habits, Events, Choices, Principles)
    │
    ▼
UserContextBuilder.build_rich(user_uid, window="7d")
    → Executes MEGA-QUERY (single Neo4j round-trip)
    → Returns UserContext with:
        context.entities_rich["tasks"|"goals"|"habits"|"events"|"choices"|"principles"]
            (each item {"entity": <the node's model>, "graph_context": {...}})
        context.submission_stats (total counts, pending, unsubmitted exercises)
    │
    ▼
ProgressReportGenerator.generate(user_uid, time_period="7d")
    → Injects context_builder: UserContextBuilder
    → Calls build_rich() for cross-domain snapshot
    → Checks cooldown (ReportTimePeriod.MIN_REPORT_COOLDOWN_MINUTES)
    → Fetches prior annotation via _fetch_previous_annotation()
    → Sends to LLM via activity_feedback.md prompt template
    → Fallback: programmatic markdown with ReportSource.AUTOMATIC
    │
    ▼
ActivityReportService.persist(report: ActivityReport)
    → All write paths converge here (LLM, AUTOMATIC, HUMAN)
    → Creates ActivityReport node in Neo4j with OWNS relationship
    │
    ▼
Next build_rich() call picks up the latest report:
    context.latest_activity_report_uid
    context.latest_activity_report_content
    context.latest_activity_report_user_annotation
    │
    ▼
User annotates report (additive or revision mode)
    → Annotation included in next LLM prompt via injection-guard boundaries
    → Feedback loop closes: activity → report → annotation → next report
```

**Key constraint:** `ProgressReportGenerator` is a cross-domain aggregator — it sits above domain backends by design. `ActivityReportBackend` handles entity persistence and privacy audit queries; `ProgressReportGenerator` handles cross-domain content aggregation. The `build_rich()` result provides the full cross-domain picture in a single query.

---

## Test Coverage

| Service | Test File | Tests | Coverage |
|---------|-----------|-------|----------|
| `TeacherReviewService` | `tests/unit/services/test_teacher_review_service.py` | 60 | 76% |
| `UserEntryService` | `tests/unit/services/test_user_entry_service.py` | 41 | 69% |

---

## See Also

- [LEARNING_LOOP_ARCHITECTURE.md](LEARNING_LOOP_ARCHITECTURE.md) — Entry-point overview: two tracks, four phases, how the MEGA-QUERY feeds the loop
- [ADR-038: Content Sharing Model](../decisions/ADR-038-content-sharing-model.md)
- [ADR-040: Teacher Exercise Workflow](../decisions/ADR-040-teacher-exercise-workflow.md)
- [Entity Type Architecture](ENTITY_TYPE_ARCHITECTURE.md)
- [Sharing Patterns](../patterns/SHARING_PATTERNS.md)
