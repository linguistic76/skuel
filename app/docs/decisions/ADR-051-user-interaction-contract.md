---
adr: 051
title: User Interaction Contract — EntityType.INTERACTION (22nd Entity Type)
status: Accepted
date: 2026-04-02
deciders: Mike
tags:
  - entity-types
  - learning-loop
  - submissions
  - zpd
related:
  - ADR-047-entity-types-replace-domain-categories
  - ADR-043-intelligence-tier-toggle
updated: 2026-12-20
related_skills: [learning-loop]
---

# ADR-051: User Interaction Contract

## Related Skills

For implementation guidance, see:
- [@learning-loop](../../.claude/skills/learning-loop/SKILL.md)

## Status

Accepted — implemented in commit `686d7b69` (entity + service) and `cb4af2c5` (UserContext wiring).

---

## Context

`ExerciseSubmission` records *what* a student submitted against an Exercise, but it
carries no information about *where in the curriculum* the student was studying when
they submitted.

This gap matters for:
- **ZPD (Zone of Proximal Development):** To assess learning readiness, ZPD needs to
  know not just which exercises a student has completed but which PathSteps and
  LearningPaths those completions occurred within.
- **Askesis (Socratic companion):** Personalized guidance requires knowing the student's
  active curriculum position, not just their submission history.
- **Learning trajectory analysis:** "Student X submitted three exercises while studying
  PathStep Y" is a different signal than three submissions across unrelated contexts.

Adding `context_path_step_uid` and `context_learning_path_uid` directly to
`ExerciseSubmission` would work but embeds curriculum-position data inside a submission
artifact, mixing two concerns. It would also prevent querying context as a first-class
dimension (e.g. "all submissions that happened during PathStep Y").

---

## Decision

Add `EntityType.INTERACTION` as SKUEL's 22nd entity type.

An Interaction is a **situated learning-loop audit record** — a first-class Neo4j node
capturing who did what, to which target, in which curriculum context, and with what
result.

**Key design choices:**

1. **Separate node, not fields on ExerciseSubmission.** Interaction is queryable as a
   graph node. Traversals like
   `MATCH (i:Interaction)-[:INTERACTION_DURING]->(ps:PathStep)` are natural Cypher.
   Embedding context fields in ExerciseSubmission would require filtering within a single
   node's properties rather than traversing relationships.

2. **Auto-created by SubmissionsService, not user-initiated.** Users don't create
   Interactions directly. `SubmissionsService._create_interaction_record()` fires after a
   successful ExerciseSubmission. Failure is logged but never propagates to the user.

3. **UI-driven deterministic context capture (updated 2026-04-02).** PathStep context
   flows from explicit UI navigation: PathStep detail → Exercise card → Submit form, via
   a `from_ps={ps_uid}` query parameter. The submit form embeds it as a hidden field;
   the upload handler carries it as `UserEntryCreateRequest.about_path_step_uid`, and
   `UserEntryService._create_interaction_record(path_step_uid=...)` writes it to
   `Interaction.context_path_step_uid` — never a guess from `UserContext`. `from_ps`
   is absent on a standalone submission (no PathStep navigation), and the record then
   carries no PathStep context. No writer sets `context_learning_path_uid`
   (`INTERACTION_WITHIN` is a modelled edge with no producer).

4. **YAML-ingestible (Phase 1).** Despite being auto-generated in production, Interaction
   has a full `EntityIngestionConfig` so test fixtures and content authors can create
   them via YAML if needed. **Amended 2026-11-23 (ADR-070 Decision 11, point 7):** the app
   records an Interaction and no vault syncs one — both refuse a `type: interaction` file.

5. **`InteractionResult` tracks pipeline progression (wired 2026-07-19).** The
   `result_status` field starts as `PENDING` and transitions forward-only as the
   report pipeline progresses:

   ```
   PENDING → SHARED_WITH_TEACHER → REPORT_GENERATED → COMPLETED
       └────────────┴──→ FAILED   (pre-report pipeline error — terminal)
   ```

   The transition table lives on the enum (`InteractionResult.allowed_from()`,
   Dynamic Enum Pattern) and the guard runs server-side, under the record's write lock,
   in `InteractionBackend.update_result_status_for_entry` (matched via `source_entity_uid`;
   amendment 2026-12-05, below), so an out-of-order or duplicate event is a logged no-op,
   alone or handled at once with another — a record never moves backwards. Trigger wiring:

   | Transition | Trigger | Mechanism |
   |---|---|---|
   | → SHARED_WITH_TEACHER | TEACHER_REVIEW turn-in shared successfully | Direct call in `UserEntryService.create_entry` (only it knows the share outcome) |
   | → REPORT_GENERATED | AI report (`EntryReportGenerated`, new event) or revision report (`UserEntryRevisionRequested`) — a report exists, loop continues | `core/events/handlers/interaction_result_handler.py` |
   | → COMPLETED | Terminal teacher feedback (`ReportSubmitted` — `submit_report` marks the submission COMPLETED+APPROVED) or post-revision approval (`UserEntryApproved`) | same handler |
   | → FAILED | Pipeline error (`UserEntryProcessingFailed`) | same handler |

   Entries with no Interaction record (journal entries, living vault entries)
   no-op through the same path — `InteractionService.record_result()` returns
   `ok(False)` when nothing matched.

---

## Implementation

**New files:**
- `core/models/enums/interaction_enums.py` — `InteractionType` + `InteractionResult`
- `core/models/interaction/interaction.py` — `Interaction(UserOwnedEntity)`, 6 fields
- `core/models/interaction/interaction_dto.py` — `InteractionDTO(UserOwnedDTO)` <!-- historical -->
- `core/services/interaction/interaction_service.py` — `create_interaction()`

**Modified files (key):**
- `entity_enums.py` — `INTERACTION = "interaction"` added (22nd value)
- `submissions_service.py` — `_create_interaction_record()` called after submission creation
- `submissions_api.py` / `submissions_ui.py` — `user_service` wired in; `_get_learning_context(explicit_ps_uid=...)` helper prefers explicit `from_ps` param over UserContext heuristic
- `path_steps_ui.py` — exercises section added; links carry `?from_ps={ps_uid}` context
- `exercises_ui.py` — "Submit →" button forwards `from_ps` query param
- `ui/submissions/forms.py` — `render_upload_form(from_ps=...)` embeds PathStep context as hidden field <!-- historical -->
- `adapters/persistence/neo4j/_knowledge_context_mixin.py` — `get_exercises_for_path_step()` added
- `core/services/ps_service.py` — `get_exercises_for_path_step()` facade method added

**New relationships:**
- `RECORDS` — `(Interaction)-[:RECORDS]->(ExerciseSubmission | ...)`
- `INTERACTION_DURING` — `(Interaction)-[:INTERACTION_DURING]->(PathStep)`
- `INTERACTION_WITHIN` — `(Interaction)-[:INTERACTION_WITHIN]->(LearningPath)`

---

## Consequences

**Phase 1 (shipped, UI enhanced 2026-04-02):**
- Every ExerciseSubmission creates an Interaction node capturing the user's curriculum
  position at submission time.
- Interaction nodes are created via `InteractionService.create_interaction()`.
- PathStep context is now captured **deterministically** via `from_ps` UI navigation:
  PathStep detail page → exercise card → submit form → hidden field → upload handler.
  Before 2026-04-02, context used `next(iter(UserContext.current_ps_uids))`, which was
  ambiguous when a student had multiple IN_PROGRESS PathSteps simultaneously.
- The "By Student" teaching admin view now shows **all** student submissions (not just
  those auto-shared via the ASSIGNED exercise pipeline), closing the gap where
  personal/standalone submissions were permanently invisible to the teacher.
- `/teaching/students` now sources students from `OWNS exercise_submission` (not
  `IN_PROGRESS PathStep`), so students who submit without curriculum enrollment appear.
- `/teaching/review/{uid}` detail query (`get_submission_detail_for_teacher`) now does
  a direct uid lookup — the previous `SHARES_WITH {role:'teacher'}` gate silently
  returned empty for standalone submissions, showing "unavailable" to the admin.

**Phase 2:**
- ✅ `result_status` is updated by the report pipeline (2026-07-19 — see Decision 5
  for the transition table and trigger wiring).
- ZPD will query `(u:User)-[:OWNS]->(i:Interaction)-[:INTERACTION_DURING]->(ps:PathStep)`
  to build situated learning evidence (deferred).
- Askesis will use Interaction history to contextualise its Socratic responses (deferred).
- `InteractionType.KU_VIEW`, `PATH_STEP_COMPLETION`, and `FORM_SUBMISSION` are reserved
  enum values for future interaction capture points.

---

## Alternatives Considered

**A. Add `context_path_step_uid` + `context_learning_path_uid` directly to `ExerciseSubmission`.**
Simple, no new entity type. Rejected because: (1) mixes submission artifact with
curriculum position context; (2) cannot query context as a graph dimension; (3) signals
that context is second-class metadata rather than a first-class event.

**B. Add a `SUBMITTED_DURING` relationship from ExerciseSubmission to PathStep.**
Cleaner than field embedding but still couples the submission artifact to curriculum
context without a queryable intermediate node. Interaction as a node enables richer
analytics (interaction counts per PathStep, result distribution per LearningPath, etc.).

---

## Amendment (2026-12-03): the step page lists turn-ins on the step's exercises

**Ruled by Mike, 2026-12-03.**

- **The step page's Submissions & Feedback section no longer reads `INTERACTION_DURING`.** It
  lists every turn-in of the learner on an exercise the step lists (`HAS_EXERCISE`), wherever
  the turn-in was handed in from — the step page, the revision page, the vault — not only those
  made during the step. That is the set the step's exercise pill reads, so the section's newest
  turn-in on each exercise is the one the pill above it reads; a removed exercise's turn-ins are
  not listed, as it draws no pill.
- **Why:** only the pill's "Submit →", drawn while an exercise is Not Submitted, carries the
  step to the Submit page; the revision page's turn-in and the vault's copy carry none. Read
  through the Interaction, the section listed first turn-ins only and never the turn-in the pill
  read once a revision was asked.
- **The edge stays written.** `UserEntryService._create_interaction_record` still records the
  step a turn-in was handed in from; it is kept for the deferred learning-evidence read named
  under Consequences, Phase 2 (ZPD's situated evidence). No read consumes it today.

## Amendment (2026-12-05): the result is read under the record's lock

- **What holds Decision 5's guard.** `InteractionBackend.update_result_status_for_entry` takes
  the record's write lock first (ADR-087's `_sg_lock` sentinel, set and removed in one clause),
  then reads `result_status` from the record matched again by uid, a variable bound after the
  lock. Of two transitions for one entry handled at once, the second waits on the first's lock,
  reads the status the first committed, and is decided as a second transition sent after the
  first is.
- **Why:** the statement read `result_status` in its first `MATCH`, where nothing is locked (the
  compare-and-set ADR-087 rejects), and only its `SET` took the lock, so two transitions handled
  at once each passed the guard on the status committed before either, and the later write
  stood. Two pairs are sent at once by doors that run independently: a teacher's report
  (`ReportSubmitted`) with an AI report (`EntryReportGenerated`), and a failed processing run
  (`UserEntryProcessingFailed`) with an AI report.
- **Measured** on `neo4j:2026.10.2`, the first transition's statement held open and the second
  seen waiting on it, over the 26 pairs that can both apply from one status (both orders, the
  same transition twice included): 21 left what no one-after-the-other order leaves, each
  second answering `True` where a second sent after the first is refused, and 13 of them ended
  on another status — a `completed` record reading `report_generated`, a `failed` one reading
  `report_generated`. With the status read under the lock, all 26 leave what one after the
  other leaves. `tests/integration/test_interaction_result_sent_at_once.py` holds the pairs and
  pins the plan: no operator before the one that takes the lock reads the status.
