---
updated: 2026-12-20
related_skills: [learning-loop]
---

# ADR-040: Teacher Exercise Workflow — Groups, Exercises, and Human Review

> **2026-04-14 — Partially superseded by [ADR-053](ADR-053-groups-first-class-and-unified-sharing.md).** The `FOR_GROUP` edge described in this ADR has been retired. Curriculum (Exercise, PathStep, LearningPath) is now shared to groups via `SHARED_WITH_GROUP` through `UnifiedSharingService`. The rest of the workflow — teacher review, submissions, OWNS-based review queue — remains current.
>
> **2026-04-14 — Partially superseded by [ADR-054](ADR-054-user-entry-unified-submissions.md).** `ExerciseSubmission` has been collapsed into `UserEntry`. The OWNS-based review queue is replaced by a symmetric `SHARED_WITH_GROUP` + `pipeline='teacher_review'` graph pattern. The learning loop (Exercise → Submission → Report → RevisedExercise) is preserved as emergent relationships rather than a type hierarchy.
>
> **2026-09-24 — Amended by [ADR-088](ADR-088-submit-and-share.md) (Submit & Share arc, PR 1).** The queue reads `SUBMITTED_TO_GROUP` — the feedback request, a link kind of its own — under the teacher's `OWNS` of an active group; `SHARED_WITH_GROUP` on a turn-in is a share with the class and never queues.
>
> **2026-09-24 — Amended by [ADR-088](ADR-088-submit-and-share.md) (Submit & Share arc, PR 2a).** The `TEAM` visibility value this ADR reserved for a future phase is deleted: `Visibility` is `{PRIVATE, PUBLIC}`, and group audience is the `SHARED_WITH_GROUP` edge, never a property value.
>
> **2026-10-12 — Partially superseded by [ADR-091](ADR-091-one-door-for-curriculum.md); changes 4 and 5 implemented.** Exercises are created and edited only in the content vault: the in-app exercise authoring (§2's PERSONAL and ASSIGNED scopes, created by a teacher) and group assignment go (ADR-091 S4). The review page and a teacher's replies on it stay: the `.md` report upload, the revision form and the approve action. A revision request always names an exercise, so the report-only revision on work with no exercise goes (N7), and `scripts/import_reports.py` (§ CLI-Based Offline Review Workflow) goes (N1). Groups and teacher review of what is submitted to a group stay. **The in-app authoring and group assignment are gone (ADR-091 change 4). The report-only revision, the import script and its export twin, and the revised-exercise create, update and delete doors are gone (change 5); a revision is sent only by the exercise's named teacher (N8).**

**Status:** Accepted. Its Group model line names the DTO tier; a Group has one frozen model, read and written by the mapper, since the tier went ([ADR-092](ADR-092-one-model-one-reader.md) D6, 2026-12-15).
**Date:** 2026-02-06
**Updated:** 2026-02-16 (ReportProject → Assignment rename), 2026-04-02 (admin fallback + auto-enrollment), 2026-04-02 (teacher feedback as .md file upload), 2026-04-02 (fix status guards for submit_report + request_revision), 2026-04-02 (review queue + dashboard stats switch to OWNS-based approach), 2026-04-03 (Assignment → Exercise rename throughout), 2026-09-27 (one review body and revision form on both teacher surfaces; the exercise read server-side; superseded copies take no action), 2026-12-07 (the turn-in door against a revision admits what its page offers; the sender's own turn-in refused)
**Author:** Claude Code

## Related Skills

For implementation guidance, see:
- [@learning-loop](../../.claude/skills/learning-loop/SKILL.md)

## Context

SKUEL needs teachers to assign work to students and review submissions. The pieces exist but aren't unified:

- `ReportType.ASSIGNMENT` — exists, no special workflow
- `ProcessorType.HUMAN` — exists, no implementation
- `MEMBER_OF` relationship — exists in enum, pre-wired in `UserRelationshipService`, no Group nodes
- `Visibility.TEAM` — exists, unused
- `SubmissionsSharingService` — sharing infrastructure works, but only for post-completion manual sharing

Two changes unify these into a coherent architecture:
1. **Group** — new entity for teacher-student class management
2. **Exercise** — instruction template with `scope`, `due_date`, `processor_type` to support teacher exercises

A teacher exercise IS an Exercise with `scope=ASSIGNED`.

## Decision

### 1. Group as First-Class Entity

Groups are the ONE PATH for teacher-student relationships. No direct TEACHES relationship.

```
(:Group {uid, name, description, owner_uid, is_active, max_members, created_at, updated_at})
(teacher:User)-[:OWNS]->(group:Group)
(student:User)-[:MEMBER_OF {joined_at, role}]->(group:Group)
```

Group uses Three-Tier type system (Pattern A): Pydantic request → GroupDTO → Group (frozen dataclass).

### 2. Exercise (Instruction Template)

Exercise provides fields for both personal and teacher-assigned workflows:
- `scope: ExerciseScope` — PERSONAL (default) or ASSIGNED
- `due_date: date | None` — only for ASSIGNED scope
- ~~`processor_type: ProcessorType` — LLM, HUMAN, or HYBRID~~ — **never implemented; withdrawn 2026-07-28**
- `group_uid: str | None` — target group for ASSIGNED scope

> **Amendment (2026-07-28): the `processor_type` clause is withdrawn.**
> It was never implemented on `Exercise` — the entity has no such field, and the
> `ProcessorType` enum it named no longer exists (ADR-054 split it into
> `Pipeline` + `ReportSource`; `scripts/health/stale_names.py` already flags the
> name as stale). The only surviving fragment was
> `ExerciseCreateRequest.processor_type`, a Pydantic field that
> `ConversionServiceV2.create_to_pure` silently discarded because it filters to
> the target dataclass's field names before construction — so the API accepted
> and documented a knob that did nothing. That field is now deleted.
>
> Processor/source discrimination is a **Report** concern, not an Exercise one:
> `EntryReport.processor_type` / `ActivityReport.processor_type` carry
> `ReportSource` (HUMAN / LLM / AUTOMATIC) and are live. See ADR-054.

A teacher exercise IS an Exercise with `scope=ASSIGNED`.

### 3. Teacher Review — OWNS-Based Discovery (updated 2026-04-03)

When a student submits against an ASSIGNED Exercise:
1. Submission status set to `SUBMITTED`
2. `FULFILLS_EXERCISE` relationship created (submission → root Exercise)
3. Teacher's review queue = `get_review_queue()` — discovers all student exercise_submissions via `OWNS`

No `SHARES_WITH` relationship is created between teacher and submission.
`verify_teacher_authority(teacher_uid, student_uid)` checks that the teacher has an explicit group oversight relationship over the student (i.e. `(teacher)-[:OWNS]->(:Group)<-[:MEMBER_OF]-(student)`). Access is role-gated (`TEACHER` role required at route level).

### 4. Submission Ownership Stays with Student

Student always owns the submission. Teacher discovers it via the review queue (OWNS-based).

### 5. UserRelationshipService: :Team → :Group

One Path Forward — `:Team` label replaced with `:Group`. No backward compatibility.

## Graph Schema

```cypher
// New nodes
(:Group {uid, name, description, owner_uid, is_active, max_members, created_at, updated_at})

// Exercise nodes
(:Exercise {uid, user_uid, name, instructions, model, context_notes, domain,
            is_active, scope, due_date, processor_type, group_uid, ...})

// Relationships
(teacher:User)-[:OWNS]->(group:Group)
(student:User)-[:MEMBER_OF {joined_at, role}]->(group:Group)
(exercise:Exercise)-[:FOR_GROUP]->(group:Group)
(submission:Submission)-[:FULFILLS_EXERCISE]->(exercise:Exercise)
```

## Consequences

### Positive
- Exercise serves both personal and teacher-assigned use cases
- Review queue uses OWNS-based discovery — catches all submissions regardless of exercise origin
- Group entity enables future features (team visibility, group analytics, bulk operations)
- Clear ownership model: students own submissions, teachers discover via role-gated queue

### Negative
- Exercise has 4 fields that are only relevant to ASSIGNED scope
- Group management adds CRUD surface area

## Alternatives Considered

1. **Separate entity for teacher vs personal exercises** — Rejected. One Exercise model with `scope` discriminator follows One Path Forward.
2. **Direct TEACHES relationship** — Rejected. Teacher-student relationship should be mediated by groups for scalability and class management.
3. **Ownership transfer on submission** — Rejected. Student should always own their work. Teacher gets access, not ownership.

## Naming History

Originally implemented as `KuProject` / `ReportProject` in code. Renamed to `Assignment` in February 2026 to align with pipeline vocabulary (Assign → Submit → Analyze → Review). Renamed again to `Exercise` in March 2026 — "Exercise" accurately describes the entity's role as an instruction template for student work (personal, assigned, or assessment).

## Implementation Notes (2026-04-02)

### Admin Fallback for Ownerless Exercises

YAML-ingested exercises have no `(teacher:User)-[:OWNS]->(exercise)` relationship.
`process_exercise_submission()` validates scope and group membership but does not
require a teacher OWNS relationship — the review queue discovers submissions via
the student's OWNS relationship, not teacher sharing.

### Auto-Enrollment into Default Group on PathStep Enrollment

`mark_in_progress()` on a PathStep now publishes a `PathStepEnrolled` event.
A handler (`core/events/handlers/path_step_enrollment_handler.py`) subscribes and
auto-enrolls the student in the admin's default group via MERGE — idempotent, silent.
This ensures ASSIGNED exercises with `FOR_GROUP` constraints are accessible to all
enrolled students without requiring explicit group management.

Default group uid: `default_group_uid(admin_uid)` — a hash of the admin's uid; the group carries `is_default = true`.
Backend methods: `GroupBackend.get_or_create_default_group()` + `ensure_group_member()`.

### `/teaching/students` Submission-Based (updated 2026-04-02)

`get_students_summary()` sources students from `OWNS exercise_submission` — any student
who has submitted work appears, regardless of PathStep enrollment. An earlier revision
used `IN_PROGRESS PathStep` as the anchor, but that excluded students who submitted
standalone work without enrolling in a curriculum path. The current query also drops the
`OPTIONAL MATCH` two-pass structure: the mandatory `OWNS` match already filters to
submitting students, so `DISTINCT student` + count aggregate in a single pass.

The review detail read (`TeacherReviewService.get_submission_detail` →
`get_entry_detail_for_teacher()`) returns an entry by uid only when it is
`SUBMITTED_TO_GROUP` an active group the teacher owns, or `SUBMITTED_TO_TEACHER` the teacher
(ADR-088 §2, §9); anything else is
`not_found` (404), so a teacher cannot tell a missing entry from another teacher's student's.
`@require_role(UserRole.TEACHER)` is the role half and this read the access half; the
revision route takes the exercise from it.

### Review Queue + Dashboard Stats — OWNS-Based (2026-04-02)

`get_review_queue()` and `get_dashboard_stats()` previously anchored on
`(teacher)-[:SHARES_WITH {role:'teacher'}]->(submission)`. This returned 0 results for
submissions from YAML-ingested exercises and any path where `auto_share_with_teacher()`
was skipped. Both methods now use the same OWNS anchor as `get_students_summary()`:

```cypher
MATCH (student:User)-[:OWNS]->(sub:Entity {entity_type: 'exercise_submission'})
WHERE student.uid <> $teacher_uid
```

Default status filter: `submitted` + `active` (pending work only). `revision_requested`
is a distinct state visible in the student detail Revision Requested sidebar section — not counted
as pending. `verify_teacher_authority()` evaluates the teacher's active group governance over the student via Neo4j.

### Teacher Review Status Guards (2026-04-02)

`TeacherReviewService` enforces Cypher-level status guards for all three review actions:

| Action | Method | Sets Submission To | Requires Submission In |
|--------|--------|--------------------|------------------------|
| Submit feedback | `submit_report()` | `COMPLETED` | `SUBMITTED`, `ACTIVE` |
| Request revision | `request_revision()` (a turn-in, by the exercise's named teacher — ADR-091 N7, N8) | `REVISION_REQUESTED` | `SUBMITTED`, `ACTIVE` |
| Approve | `approve_report()` | `COMPLETED` | `REVISION_REQUESTED` |

- `SUBMITTED` — newly submitted by student (initial submission)
- `ACTIVE` — resubmitted after a revision cycle

Feedback and a revision request accept either status (`REVIEWABLE_ENTRY_STATUSES`) because
the teacher sees the same review page regardless of which cycle the submission is in. The
review page and the per-student panel render one body (`render_review_body`) whose action
rule reads the same constant, so neither offers a form the service refuses; a superseded
copy (a newer version the teacher can see was handed in) takes no action at all — the
write statements refuse it themselves (`SUPERSEDED_COPY` for the reviewing teacher), so a
newer copy filed between the page load and the click still wins.

### Turning In Against a Revision (2026-12-07)

The turn-in door admits a turn-in against a revised exercise exactly when the revision's page
offers one (`student_turn_in`): to the student it is addressed to, while it is to do, or once
turned in with nothing newer sent on that turn-in (a report on it, with no revision, changes
nothing). Otherwise it refuses at 422, in the student's words (`TurnInRefusal.student_words`, named for
the pages in `core/models/exercises/revision_turn_in.py`), in the page's order:

| The revision | Code | Words |
|--------------|------|-------|
| its exercise is removed | `BUSINESS_EXERCISE_REMOVED` | "This exercise was removed, so a turn-in can no longer reach your teacher." |
| a newer revision was sent on the turn-in its state rests on | `BUSINESS_NEWER_REVISION_SENT` | "Your teacher has sent a newer revision of this exercise, revision N. Turn in against it instead." |
| it is closed (its teacher approved the entry it answers) | `BUSINESS_REVISION_CLOSED` | "Your teacher approved the work this revision asked you to revise, so it is closed and takes no turn-in." |

The write decides it: the turn-in statement composes the revision page's own reads
(`build_turn_in_refusal`: the exercise title read, the successor read, the state rule) after it
takes the root exercise's turn-in lock, so a turn-in whose statement reads the revision's
approval stamp after an approval committed is refused, and nothing is written; an approval that
commits while the turn-in is in flight is not read (the tie, below). Every door that files a turn-in goes through
it: the upload, the JSON and the structured-form doors, and a vault note's frozen copy (its sync
error says the same words). The Submit page draws the refusal in place of its form, and a form
drawn before the revision changed shows the door's words inside it.

Only the student a revision is addressed to answers it. The reference claim check
(`query_user_can_use_exercise`) admits a student in progress on a step an exercise is linked to,
or the student a revision names; owning the target is no claim, and neither is a step whose file
lists a revision among its exercises, so the teacher who sent a revision is refused at 403
(`FORBIDDEN_SUBMIT_FOR_EXERCISE`), like anyone else. The Submit page opens for her and says "You
sent this revision. Only the student it is addressed to can turn it in."

**The tie.** A turn-in writes its entry, then its feedback request, in two statements, and the
approval is not locked against the turn-in. One at a time, the order decides: an approval then
a turn-in refuses the turn-in; a turn-in asking for review then an approval refuses the approval
(a newer version was handed in); a turn-in asking no one then an approval lands both. An approval
that commits while a turn-in is in flight reads no feedback request on the newer turn-in, so both
land: one that commits after the turn-in statement read the revision's approval stamp (the
statement locks the root exercise, not the entry the revision answers), or between the
turn-in's entry and its feedback request. Where both land, one at a time or in flight, the revision reads turned in
(its state's first arm) and the entry it answers approved. That state stays possible, as before
the door's rule, and its readers stay pinned (`tests/integration/_revision_rig.py`,
`request_after_approval`).

The three HTMX-targeted routes (`/api/teaching/review/{uid}/report`,
`/api/teaching/review/{uid}/revision`, `/api/teaching/review/{uid}/approve`) return
FastHTML FT components (not JSON) so HTMX can inject inline success/error banners
into the submission's `#review-result-{uid}` div.

### A Revision Outlives the Entry It Answers (2026-12-08)

A revision answers one entry (`submission_uid`), and its teacher owns it. The entry can be
deleted after the revision was sent: by its student (`POST /api/user-entries/delete`), by the
teacher it asks (the student page's row delete, `POST /api/teaching/submissions/{uid}/delete`),
and by an admin's erasure of the student's account (`hard_delete_user`), which deletes
everything the student owns. The History page refuses to delete an entry that has feedback, and
an entry a revision answers has its report from the request on (the one statement writes both). A vault note is never a feedback request (its
filed copy is), so a vault deletion never takes an entry a revision answers. A delete takes the
entry, its content and its edges, the report's `REPORT_FOR` among them. It leaves the revision,
still naming the gone entry, and the report, every later version and every turn-in against the
revision. The delete doors are as they were.

**The revision's state reads nothing of the entry it answers** (`build_revision_state`):

- **Closed** is the revision's own stamp, `answer_approved_at`. The approval
  (`UserEntryBackend.approve_and_get_linked_kus`) writes it on every revision whose
  `submission_uid` names the entry, in the statement that writes `completed`, under the
  entry's lock (`lock_entry`), with the instant it writes as the entry's `updated_at`. It is
  node state (`RevisedExercise.NODE_STATE`): the rule reads it, no model field does. An approval
  refused writes none.
- **The stamp's one writer.** The approval is the one writer that moves an entry a revision
  answers to `completed`, and nothing moves such an entry out of it:
  - the report and the revision request write from `submitted` or `active` only
    (`REVIEWABLE_ENTRY_STATUSES`);
  - a revision is written only on a `teacher_review` entry (the request door's detail read
    refuses any other);
  - no door changes a `teacher_review` entry's pipeline or status: the JSON upsert refuses a
    filed submission (400), a vault note is never one, and the update door writes neither;
  - processing does nothing on a `teacher_review` entry, and the process door refuses a
    pipeline swap for one;
  - no door writes a feedback request on an entry of another pipeline.

  So the stamp and the entry's status say the same while the entry stands, and the stamp
  outlives it.
- **A later version** is sought by the revision's own exercise (`original_exercise_uid`) and
  time (`created_at`): an entry of its student on that lineage, handed in after the revision
  was sent. The revision door reads the revision's exercise from the answered entry's turn-in
  snapshot (`turn_in_exercise_uid`; a turn-in against a revision snapshots the root). A
  turn-in's revision number is the highest on its lineage plus one, under the root's lock. So
  wherever the answered entry stands with its snapshot, this finds what its snapshot and
  revision number found.
- **Old data.** Where the answered entry carries no snapshot (written before turn-ins carried
  one), no later version was ever found through it; the revision's own exercise finds one. On
  the live graph when this shipped, 0 of 1 revisions read differently.

What a delete leaves:

| Deleted | The revision reads | Why |
|---|---|---|
| the entry an approval answered | **closed**; the turn-in door refuses it (`BUSINESS_REVISION_CLOSED`) | the stamp is the revision's |
| the entry it answers, with a later version standing | **turned in**, resting on the later version | the later version is sought by the revision's exercise |
| a turn-in against the revision | **to do** (re-opened), unless the approval or another turn-in or later version answers it | nothing that answers the revision exists any more |
| a later version | **to do** (re-opened), on the same terms | the same |

Deleting the entry a revision still to do answers leaves it to do. Its student can still answer
it: a turn-in against it, or the exercise handed in afresh. The second now turns it in as a
later version, as the same hand-in does with the answered entry present; while the later-version
arm read the answered entry, the revision stayed to do.

Where the approved work is gone, the pages keep the approval and link nothing:
- the student's line keeps "Your teacher approved your work: there is nothing more to turn in.",
  on the revision page and in the report page's box;
- the teacher's line reads "You approved <student>'s work. It has since been deleted."

An approval committed before the stamp existed wrote none. The live graph held no revision
answering a completed entry when the stamp shipped, so none is backfilled.

**The lock order.** The approval now writes the answering revisions while it holds the entry's
lock: the entry first, then each revision that answers it. No review, turn-in or delete door
takes the two in the other order:
- the turn-in locks the root exercise and writes its edges onto the revision and the root; it
  writes nothing on the entry the revision answers;
- the revision request locks its entry and creates a new revision;
- a delete of an entry locks the entry and the far end of each of its edges. A revision is a far
  end only of a turn-in's `FULFILLS_REVISED_EXERCISE`, and that turn-in is not the entry the
  revision answers.

An account erasure (`hard_delete_user`) deletes everything the account owns in one statement,
in no set order. The student's erasure can lock a revision (the far end of his turn-in against
it) before the entry it answers; the teacher's can lock her revision before the entry her
report names. Sent at once with an approval of that entry, the two can deadlock, which the
approval alone, holding one lock, could not. The server ends one, and the driver sends an
auto-commit statement a deadlock ended again (ADR-087, amendment 2026-12-05). This case is read
from the statements, not measured.

`tests/integration/test_revision_outlives_its_answered_entry.py` sends the approval with a
turn-in against the revision, and with the delete of the entry: one after the other in each
order, and at once many times. Each mix has its control, the same rounds with the stamp taken
out. One after the other, each order leaves its state:
- with the delete: approval first, the revision is closed and stays closed after the delete
  (to do without the stamp); delete first, the approval is refused and the revision is to do;
- with the turn-in: approval first, the turn-in is refused and the revision is closed (without
  the stamp the turn-in lands); turn-in first, the approval is refused (a newer version was
  handed in) and the revision is turned in.

At once, no round answers a server error, and each leaves a state one order leaves, or, for the
turn-in, both landing (the tie, above), which leaves it turned in. No at-once round is required
to have sampled a given order.

### Teacher Feedback as Markdown File Upload (2026-04-02)

The review form at `/teaching/review/{uid}` now accepts a `.md` file upload instead of
a plain textarea. This aligns with SKUEL's `.md`-first document format and allows teachers
to write rich, structured feedback in Obsidian or any text editor before submitting.

**How it works:**
- Teacher uploads a `.md` file via the "Submit Feedback" form (multipart/form-data)
- File content → the EntryReport's `processed_content`
- File saved to `data/reports/{teacher_uid}/{submission_uid}/feedback-<token>.md`
- File path → the EntryReport's `report_file_path`
- Students download feedback via `GET /api/reports/{report_uid}/download` (attachment)

**Request Revision** is a form, not a file: `RequestRevisionRequest.instructions` (required),
and for a turn-in the categorized feedback points and an optional rationale, to
`/api/teaching/review/{uid}/revision`. The route reads the exercise from the gated detail of
the submission — never from the form — and files an EntryReport plus a RevisedExercise
against it. *(ADR-091 N7, N8: work with no exercise gets a report and no revision, and only the
exercise's named teacher may send one; the review page shows the reason in place of the form.)*
`SubmitReportRequest` was removed; feedback ingestion is now file-only for HUMAN reports.

### CLI-Based Offline Review Workflow (2026-04-02)

> **Superseded by [ADR-091](ADR-091-one-door-for-curriculum.md) N1 (change 5).** Both scripts are
> deleted: a teacher's reply is sent from the review page. The section below is the record.

Teachers can export their entire review queue to local markdown files, review and
annotate offline (in Obsidian or any text editor), then import the reports back in
a single batch — bypassing the web UI entirely.

**Two scripts in `scripts/`:**

```bash
# Export pending submissions → ~/skuel-reviews/pending/<uid>.md
uv run scripts/export_submissions.py --teacher-uid <uid>

# Import written reports → posts ExerciseReports, moves files to imported/
uv run scripts/import_reports.py --teacher-uid <uid>
```

**Report file format** (`~/skuel-reviews/done/<uid>.md`):
```markdown
---
submission_uid: es_abc123
action: report        # report (default) | revision | approve
---

Your feedback here as markdown...
```

Both scripts use the same `TeacherReviewService` methods as the web UI
(`submit_report`, `request_revision`, `approve_report`). The `pending/` export
files are read-only — teachers write reports as separate files in `done/`.

**Pending-State Reconciliation:**
To prevent feedback from being silently lost if a teacher writes a report in `done/<uid>.md` but forgets to run the import script (or if an import fails), a reconciliation mechanism is built-in:
1. `export_submissions.py` writes an `export_manifest.json` containing the UIDs of all exported submissions.
2. `import_reports.py` validates this manifest after importing. Any file from the manifest that has not been successfully imported is explicitly flagged in the terminal.

**Design Evolution & Open Questions:**
While this effectively solves the offline-first "silent loss" problem, there are open questions about the strength of the design and its future evolution:
- **Manifest State Management**: The current `export_manifest.json` is local and overwritten on every export. What happens in multi-device workflows where a teacher exports on a desktop but imports on a laptop?
- **Two-Way Sync**: Is a one-directional manifest sufficient, or should the CLI evolve towards a robust bidirectional state-sync (perhaps maintaining an internal SQLite cache or leveraging Git-like content addressability)?
- **Automated Workflow**: Should the reliance on a distinct `import_reports.py` execution be eliminated entirely via a background directory watcher (e.g. `watchdog`) that imports files the moment they are saved to `done/`?
- **In-Band Error Reporting**: Currently, errors during import (like invalid frontmatter) are logged to the terminal. Could the system automatically append an `ERROR` banner to the Markdown file itself to notify the teacher directly in Obsidian?
- **Multi-Teacher Conflicts**: Does the manifest appropriately handle scenarios where another teacher approves the submission via the web UI while it sits locally in `pending/`?

## Related

- **ADR-038**: Content Sharing Model (SHARES_WITH infrastructure)
- **Phase 3 (Future)**: Visibility.TEAM implementation, group analytics, bulk operations
