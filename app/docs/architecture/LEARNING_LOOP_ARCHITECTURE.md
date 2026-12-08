---
title: Four-Phase Learning Loop
updated: 2026-12-08
status: current
category: architecture
related:
- REPORT_ARCHITECTURE.md
- ENTITY_TYPE_ARCHITECTURE.md
related_skills: [learning-loop]
---

# The Four-Phase Learning Loop

> "Knowledge is learned by doing, evaluated by responding, and refined by reflecting."

The Four-Phase Learning Loop is the **core purpose of SKUEL**. Every feature in the
codebase either feeds this loop, supports its infrastructure, or should be questioned.

Learning is not consuming content. Learning is what happens when knowledge changes how you
act, decide, and live. SKUEL models this through four phases: **how you practise**
(Exercise), **what you produce** (UserEntry), **what the system says back**
(EntryReport), and **how the teacher guides revision** (RevisedExercise). PathStep
is the *curriculum anchor* — the knowledge the loop exists to transmit — linked via
`(PathStep)-[:HAS_EXERCISE]->(Exercise)`. It sits outside the cycle as context, not as a phase.

Every layer is a frozen Python dataclass. Every connection is a Neo4j graph relationship.
Every measurement flows from real user behaviour, not self-reported progress.

> **Superseded in part by [ADR-091](../decisions/ADR-091-one-door-for-curriculum.md)
> (2026-10-12).** Every exercise is a content-vault file naming its teacher:
> Mike writes it into the content vault (another teacher sends theirs to him), and it enters SKUEL
> through the content-vault sync, not through the app. A teacher's reply (the report, the revision
> request, the approve action) stays on the review page. A revision request always names an
> exercise and is sent by that exercise's teacher, and a sent revision is not edited or deleted.
> The exercise create and edit doors and group assignment are gone (change 4); the report-only
> revision and the revised-exercise create, update and delete doors are gone (change 5).

---

## Related Skills

For implementation guidance, see:
- [@learning-loop](../../.claude/skills/learning-loop/SKILL.md)

## The Loop

```
╔══════════════════════════════════════════════════════════════════════════╗
║                     FOUR-PHASE LEARNING LOOP                             ║
╠══════════════════════════════════════════════════════════════════════════╣
║                                                                          ║
║  CURRICULUM TRACK (artifact-based)                                       ║
║                                                                          ║
║  (anchor)                                                                ║
║  [PathStep] ──HAS_EXERCISE──▶ [Exercise] ──▶ [UserEntry] ──▶ [EntryReport]
║   admin                       teacher       student            teacher/AI║
║   creates                     assigns       produces           responds  ║
║                                                                 │        ║
║                                                                 ▼        ║
║                                                        [RevisedExercise] ║
║                                                         teacher creates  ║
║                                                        targeted revision ║
║                                                                 │        ║
║                                                                 ▼        ║
║                                              [UserEntry v2] ──▶ ...      ║
║                                                                          ║
║   Phases: 1 Exercise → 2 UserEntry → 3 EntryReport → 4 RevisedExercise║
║   PathStep is the curriculum anchor, not a phase.                        ║
║                                                                          ║
║  ACTIVITY TRACK (aggregate-based)                                        ║
║  ────────────────────────────────────────────────────────────────────    ║
║  [Tasks + Goals + Habits + Events + Choices + Principles]                ║
║       + [KU mastery + LP progress + PS progress]                         ║
║                    ↓ (over time window)                                  ║
║             [ActivityReport] ←── AI or Admin                             ║
║                                                                          ║
╚══════════════════════════════════════════════════════════════════════════╝
```

---

## Two Tracks

**The loop has two entry points.** Both close the loop: work is done, the system responds.

| Track | Entry Point | Report Entity | Who Responds |
|-------|------------|-----------------|--------------|
| **Curriculum** | Student uploads a file against an Exercise | `ENTRY_REPORT` | Teacher or AI (via Exercise instructions); the AI report is triggered by the submission owner (self-serve, `POST /api/exercises/report`, ADR-043 tier-gated) or a teacher the entry was submitted to (ADR-088 §2), each with the exercise the entry fulfils |
| **Activity** | User's lived practice over a time window | `ACTIVITY_REPORT` | AI (scheduled or on-demand) or Admin |

Activity Domains are **equal** entry points — not secondary. A user's Tasks, Goals, Habits,
Events, Choices, and Principles receive the same feedback infrastructure as curriculum work.
The mechanism differs, but the loop closes either way.

> **"Submission" — conceptual vs structural.** This document uses "submission" in two
> senses that must not be conflated. The **conceptual submission** in the Activity Track is
> the user's lived practice across all six Activity Domains over a time window — it is
> implicit, never uploaded, and produces an `ACTIVITY_REPORT`. The **structural submission**
> (`EntityType.USER_ENTRY`) is a file a student explicitly uploads against an Exercise in the
> Curriculum Track and produces an `ENTRY_REPORT`. `ActivityReport` inherits
> `UserOwnedEntity` directly — it has no file fields. `UserEntry` carries file fields and a
> `pipeline` discriminator (ADR-054). When reading code that touches both tracks, keep this
> distinction in mind: the loop closes differently in each track even though the pedagogical
> concept is the same.

---

## Curriculum Anchor: PathStep — The Teaching Composition

> **PathStep is knowledge. Exercise is applied knowledge. This hierarchy is fundamental
> to SKUEL: the loop exists to transmit what PathStep carries, and Exercise is the
> instrument of transmission.**

PathStep and Exercise are not peers. Exercise is subordinate to PathStep — the same
structural relationship as sub-goal under parent goal. See
[CURRICULUM_GROUPING_PATTERNS.md](CURRICULUM_GROUPING_PATTERNS.md)
for the full hierarchy.

**What:** THE curriculum content entity — composes atomic Kus into coherent narrative and
sits within LearningPaths. Admin-created and shared across all users. PathStep-anchored
Exercises link via `(PathStep)-[:HAS_EXERCISE]->(Exercise)`, written by the content-vault
sync from `exercise_uids:` in PathStep YAML.
PathSteps compose atomic Kus via `(PathStep)-[:USES_KU]->(Ku)`.

**Historical note:** The former `Lesson` entity type was merged into `PathStep` in April 2026.
PathStep is now the single curriculum content entity; there is no separate Lesson layer.

**EntityType:** `EntityType.PATH_STEP`
**Loop role:** The *why* — the knowledge the loop exists to transmit. PathStep is the
curriculum anchor, not a phase of the loop; it supplies context the four phases cycle against.
**See:** [ASKESIS_PEDAGOGICAL_ARCHITECTURE.md](ASKESIS_PEDAGOGICAL_ARCHITECTURE.md) — Askesis scaffolds PathStep discovery via ZPD-aware Socratic dialogue.
**See:** [PATHSTEP_CONTENT_ARCHITECTURE.md](PATHSTEP_CONTENT_ARCHITECTURE.md) — body content storage via `HAS_CONTENT`.

### PathStep ↔ Exercise Storage Design

The connection between PathStep and Exercise is the graph edge
`(PathStep)-[:HAS_EXERCISE]->(Exercise)`, written by the content-vault sync from the step's
`exercise_uids:` list. It is the authoritative link: following a relationship edge in Neo4j is
a constant-time pointer lookup, so "which exercises belong to this PathStep?" needs no
property on the PathStep. A PathStep can anchor several exercises, which a scalar property
could not hold.

An exercise's vault file may also set `path_step_uid`, a reverse pointer read straight off
the Exercise node. Nothing writes it in the app (an exercise is authored only in the
content vault, ADR-091 S4), so the edge is the membership and the property is an optional
convenience the author keeps in step.

### Layer 1: What You Can Learn

**File:** `core/models/pathways/path_step.py`

A PathStep is a frozen dataclass — immutable once created, like a published textbook
page:

```
PathStep (frozen dataclass, inherits Curriculum → Entity)
├── Identity:    uid, title, description, domain
├── SEL Lens:    sel_category (SELCategory | None) — optional filter, not inherent
├── Difficulty:  learning_level, estimated_time_minutes, difficulty_rating (0.0-1.0)
├── Quality:     quality_score, complexity, semantic_links
└── Substance:   times_applied_in_tasks, times_practiced_in_events, ...
```

**Atomic Kus:** PathSteps compose atomic `Ku` entities (`EntityType.KU`, extends `Entity`
directly — lightweight ontology nodes in `core/models/ku/ku.py`). The substance and mastery
tracking described below applies to PathSteps; atomic Kus are reference nodes.

#### SEL Navigation Lens

A PathStep *may* carry an `sel_category` — a classification into the Social Emotional Learning
framework. SEL is a navigation lens over KUs, not an inherent property of every piece of
knowledge. `sel_category` is typed as `SELCategory | None` with a default of `None`; no
silent default is injected.

| SELCategory | Human Meaning |
|---|---|
| `SELF_AWARENESS` | Understanding your emotions, values, strengths |
| `SELF_MANAGEMENT` | Managing emotions and achieving goals |
| `SOCIAL_AWARENESS` | Understanding and empathising with others |
| `RELATIONSHIP_SKILLS` | Building healthy relationships |
| `RESPONSIBLE_DECISION_MAKING` | Making ethical, constructive choices |

The `SELCategory` enum lives in `core/models/enums/learning_enums.py`. It carries
presentation logic: `get_icon()`, `get_color()`, `get_description()`.

The `PsAdaptiveService` uses `sel_category` as a filter — `find_by(sel_category=category.value)` —
to surface PathSteps grouped by SEL competency. PathSteps without a meaningful classification
simply won't appear in category-filtered views: not all knowledge fits neatly into an SEL lens.

#### How PathSteps Are Born: Markdown to Graph

PathSteps originate as Markdown files with YAML frontmatter in the Obsidian vault
(default `/home/mike/0bsidian/0vault/`, configurable via `INGESTION_PATH`). The ingestion
pipeline (`core/services/ingestion/`) parses the frontmatter, including the optional
`sel_category` field.

Once in Neo4j, PathSteps connect through graph relationships:

```cypher
(p1:PathStep)-[:REQUIRES_KNOWLEDGE]->(p2:PathStep)  // Prerequisites
(p1:PathStep)-[:ENABLES_KNOWLEDGE]->(p2:PathStep)   // What mastering this unlocks
(moc:Entity)-[:ORGANIZES]->(p:PathStep)              // MOC grouping (non-linear)
(p:PathStep)-[:USES_KU]->(ku:Ku)                     // Composes atomic Kus
(lp:LearningPath)-[:HAS_STEP]->(p:PathStep)          // Ordered within a path
```

### Layer 2: How You're Learning It — Mastery Tracking

**File:** `core/models/pathways/mastery.py`

When a user interacts with a PathStep, pedagogical relationships (`VIEWED`, `IN_PROGRESS`,
`MASTERED`, `BOOKMARKED`, `MARKED_AS_READ`) are created between `:User` and `:PathStep`. The
`Mastery` dataclass models what that relationship means:

```
Mastery (frozen dataclass)
├── Identity:    uid, user_uid, knowledge_uid
├── Mastery:     mastery_level (MasteryLevel), mastery_score (0.0-1.0)
├── Confidence:  confidence_score (0.0-1.0)
├── Velocity:    learning_velocity (LearningVelocity), time_to_mastery_hours
├── Evidence:    mastery_evidence, last_reviewed, last_practiced
└── Preferences: preferred_learning_method (ContentPreference)
```

`MasteryLevel` tracks a seven-stage progression that mirrors how humans actually learn:

```
UNAWARE → INTRODUCED → FAMILIAR → PROFICIENT → ADVANCED → EXPERT → MASTERED
```

The `PsMasteryService` (`core/services/ps/ps_mastery_service.py`) manages pedagogical
progression: `VIEWED` → `IN_PROGRESS` → `MASTERED`. KU mastery publishes `KnowledgeMastered`,
which triggers the learning progress event chain — see
[LEARNING_PROGRESS_EVENT_CHAIN.md](LEARNING_PROGRESS_EVENT_CHAIN.md).

`LearningVelocity` tracks how fast a user learns in different domains — not as a judgment
but as data for personalisation. A user who learns yoga slowly but Python quickly gets
different time estimates for each.

`LearningPreference` captures what works for a specific person: preferred content types,
session duration, whether they learn better with examples, top-down vs bottom-up approach.
This profile evolves from actual learning patterns, not questionnaires.

### Layer 3: Whether It's Changing Your Life — Substance Scoring

**File:** `core/models/pathways/path_step.py`

The `substance_score()` method on the `PathStep` dataclass measures how knowledge is **lived**,
not just consumed:

| Application Type | Weight | Max | What It Measures |
|---|---|---|---|
| Habits | 0.10/each | 0.30 | Lifestyle integration — knowledge becomes behaviour |
| Journals | 0.07/each | 0.20 | Metacognition — user reflects on what they learned |
| Choices | 0.07/each | 0.15 | Decision wisdom — knowledge informs real decisions |
| Events | 0.05/each | 0.25 | Practice — dedicated time applying knowledge |
| Tasks | 0.05/each | 0.25 | Application — knowledge used in real projects |

Substance decays over time using exponential decay with a 30-day half-life (`_decay_weight()`).
Knowledge never fully disappears (floor at 0.2), but it fades without practice — exactly like
human memory.

The substance fields on the `PathStep` model (`times_applied_in_tasks`,
`times_practiced_in_events`, etc.) are updated via the event-driven architecture. When a user
completes a task that references a PathStep, `PsService` handles the
`knowledge.applied_in_task` event and atomically increments the counter in Neo4j.

### The Adaptive Service: Connecting the Layers

**File:** `core/services/ps/ps_adaptive_service.py`

`PsAdaptiveService` answers the question: **"What should this person learn next?"**

**Personalised curriculum delivery** (`get_personalized_curriculum`):

```
1. Load user's learning intelligence (masteries, paths, velocity)
2. Query all PathSteps in the requested SEL category
3. Filter by readiness:
   - Not already mastered
   - Prerequisites met (via REQUIRES_KNOWLEDGE graph traversal)
   - Appropriate for user's current level
4. Rank by learning value:
   - Enables many future PathSteps (×10) — high leverage
   - Matches preferred difficulty (×20) — flow state
   - Fits available time (×15) — practical
   - Foundational / no prerequisites (×5) — unblocked
   - Quick win (×10) — momentum
5. Return top N recommendations
```

**`CurriculumProgress`** (`core/models/pathways/learning_progress.py`) — a frozen snapshot of
a user's progress through one SEL category, tracking path-step-level completion.

`completion_percentage` (`steps_mastered / total_steps`) and `current_level` are computed at
construction, never passed in. The level is `learning_level_for(steps_mastered)` — absolute
counts of the category's mastered PathSteps (5 → INTERMEDIATE · 12 → ADVANCED · 20 → EXPERT),
the one rule and the one count `PsAdaptiveService` also filters recommendations by, so a
category's reported level and its curriculum agree. `steps_available` counts the steps that
filter would recommend; the category's prerequisites are read in one round trip
(`PsBackend.query_prerequisite_uids`).

`needs_attention()` returns `True` if a user started a category but hasn't touched it in
7+ days — a signal for the UI.

**`LearningJourney`** (`core/models/pathways/learning_progress.py`) — progress across all
five SEL categories:

```
LearningJourney
├── user_uid
├── category_progress: dict[SELCategory, CurriculumProgress]
└── overall_completion: float (0-100)
```

`get_next_recommended_category()` implements pedagogical ordering:
1. Self-Awareness first (foundation of all SEL)
2. Self-Management second (builds on self-awareness)
3. Whichever category has least progress (balanced growth)

`is_well_rounded()` checks if no category is more than 30% behind the average — the system
values breadth alongside depth.

### UI: Making Learning Visible

The PathStep detail page (`/explore/ps/{uid}`) is the primary surface. A flat index at
`/path-steps` lists enrolment-aware PathSteps (Start / In Progress / Mastered). Adaptive
curriculum recommendations and the SEL journey are served as JSON (`/api/path-steps/journey`,
`/api/path-steps/curriculum/{category}`) and as staged HTMX fragments no page loads yet
(`ui/patterns/curriculum_adaptive.py`); see `docs/domains/ps.md` § Adaptive curriculum.

**Routes:**

| Route | Purpose |
|---|---|
| `GET /explore/ps/{uid}` | PathStep detail page — learning loop anchor |
| `GET /explore/ps/{uid}/applied` | HTMX fragment: how the signed-in reader has applied what the step teaches |
| `GET /path-steps` | Flat PathStep index |
| `GET /api/path-steps/*` | PathStep API (CRUD + intelligence) |

---

## Phase 1: Exercise — The Assignment

**What:** The teacher's directive. Instructions for what students should produce, with an
LLM prompt embedded for AI-assisted feedback. Every exercise is a content-vault file naming
its teacher (`(Exercise)-[:REVIEWED_BY]->(User)`), hanging from the PathSteps that list it,
and owned by no user (ADR-091 S2–S4); the app reads it and has no door to create or edit it.

**EntityType:** `EntityType.EXERCISE`
**Loop role:** The *how* — operationalises PathStep content into a concrete task. The `instructions`
field serves double duty: directive for the student AND prompt for the AI when generating
`ENTRY_REPORT`.

**See:** [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) —
Exercise pipeline and teacher workflow.

---

## Phase 2: UserEntry — The Student's Work

**What:** The student's artifact. Two submission modes typed by `SubmissionModality`:
file upload (`FILE_UPLOAD` — audio, text, image processed into `processed_content`) or
structured form (`STRUCTURED_FORM` — inline form responses stored as JSON). The Exercise's
`expected_modality` field determines which path the UI presents. Post-ADR-054, `UserEntry`
is the unified user-authored content type, discriminated by its `pipeline` field for how the
content should be processed.

**EntityType:** `EntityType.USER_ENTRY`
**Loop role:** The *evidence* — the student's demonstration of engagement with PathStep content.
Without it, the Curriculum Track has no student voice.

**Turn-in fields (set at creation, no graph query needed):**
- `fulfills_exercise_uid` — the exercise named at submission time (an Exercise or a RevisedExercise UID), from `UserEntryCreateRequest.fulfills_exercise_uid`. The graph edges are the authoritative source.
- `turn_in_exercise_uid` / `turn_in_exercise_title` / `turn_in_revision` — the turn-in snapshot: the **root Exercise**, its title as it read at submission, and which attempt this is (1 = first). The writer (`UserEntryBackend.create_with_exercise_link`) mints the revision in the statement that creates the entry — one more than the highest revision among the owner's entries already fulfilling that root, so a deleted attempt's number is not minted onto a second living entry — and writes the same number on the `FULFILLS_EXERCISE {revision}` edge. An untitled turn-in is titled `"<root title> v<revision>"`.

The snapshot makes the Python model self-describing without a round-trip to the graph, and it outlives the exercise. Note: `FULFILLS_EXERCISE` always points to the root Exercise (see below); `fulfills_exercise_uid` may name a RevisedExercise for a revision submission.

**See:** [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) —
full pipeline from upload to sharing and teacher review queue.

### Phase 2.5: Interaction — The Situated Audit Record

Every UserEntry immediately spawns an **Interaction** node — a first-class
Neo4j entity capturing *where in the curriculum* the student was when they submitted.

**EntityType:** `EntityType.INTERACTION` (22nd entity type)
**UID prefix:** `ia_`
**Key fields:** `context_path_step_uid`, `context_learning_path_uid`, `target_uid` (exercise),
`source_entity_uid` (back-pointer to UserEntry), `result_status` (forward-only:
PENDING → SHARED_WITH_TEACHER → REPORT_GENERATED → COMPLETED, or FAILED pre-report —
transitions driven by the report pipeline via `interaction_result_handler`, ADR-051 Phase 2;
each transition finds the record by its `source_entity_uid`, on the schema manager's
`interaction_source_entity_uid_idx`, never by reading every learner's records)

**Graph relationships:**
```cypher
(interaction)-[:RECORDS]->(submission)           // back-pointer to source artifact
(interaction)-[:INTERACTION_DURING]->(pathstep)  // curriculum position
(interaction)-[:INTERACTION_WITHIN]->(lp)        // path enrollment
```

**How context is captured deterministically:** one link carries the step to the Submit page:
the step page's exercise pill, "Submit →", drawn while the exercise is Not Submitted
(`/submissions/submit?exercise_uid=…&from_ps={ps_uid}`). The exercise's own page
(`/exercises/get?uid=`, the step page's exercise title) and the revision page's turn-in open the
Submit page without it, so a later version or a turn-in against a revision records no step.
The Submit page embeds `from_ps` as a hidden form field. The upload handler carries it as
`UserEntryCreateRequest.about_path_step_uid`; `UserEntryService._create_interaction_record`
writes it to `Interaction.context_path_step_uid` — never a guess from `UserContext`.
The uid is a request field, so it is admitted before the entry is written
(`AudienceResolver.validate_references`): a published PathStep, or the entry is refused
as the PathStep not found — the same answer for a uid that names nothing, another
user's entity, another kind of node and a draft.
This means Interaction records have reliable, auditable situated context.

**Auto-created, best-effort:** Failure never blocks the submission. No UI affordance needed.

**Deferred work:** ZPD and Askesis will query
`(u:User)-[:OWNS]->(i:Interaction)-[:INTERACTION_DURING]->(ps:PathStep)` to reason
about *where in the curriculum* evidence was generated — not just what the student submitted.

**See:** `docs/decisions/ADR-051-user-interaction-contract.md`

---

## Phase 3: EntryReport — The Response

**What:** The evaluation. Two structurally distinct entities cover the two tracks.
Both say "here is what your work means."

### 3a. ENTRY_REPORT — Response to an Artifact

**What:** Evaluation of a specific `UserEntry`. One artifact in, one
`EntryReport` node out. Two sources: teacher writes (`HUMAN`) or AI evaluates
via the Exercise's `instructions` field (`LLM`). The LLM report is triggered
by the submission OWNER (self-serve — `POST /api/exercises/report`, per-user
ADR-043 FULL-tier gate) or by a teacher the entry asks for feedback
(`SUBMITTED_TO_GROUP` or `SUBMITTED_TO_TEACHER`, ADR-088 §2, §9). `EntryReportService.admit_report` decides, pins both callers to
the exercise the entry fulfils, and returns the `AdmittedReport` proof
`generate_report` requires; every refusal is a 404.

**EntityType:** `EntityType.ENTRY_REPORT`
**Self-describing outcome:** Each report records its `assessment_outcome` (`AssessmentOutcome` enum):
`APPROVED` (teacher approved, mastery 0.8), `NEEDS_REVISION` (teacher requests resubmission),
or `AI_EVALUATED` (LLM feedback, mastery 0.6, awaiting teacher review).

**Structural position:** Leaf domain. Reads flow through `EntryReportBackend`
(typed `get` + `list_for_submission` — `subject_uid` is projected from the
`REPORT_FOR` edge, not stored as a node property). Writes flow through
`EntryReportBackend.create_report_node` (and `create_report_and_revised_exercise` for a
revision request), which write only for a submission its student owns, and read the
submission's status only under its write lock (`lock_entry`, taken at the statement's first
write), so of two sends at once the second is refused as a second send made after the first is. Both are reached via `EntryReportService`,
the single service entry point (`EntryReportOperations` / `EntryReportBackendOperations`
protocols in `core/ports/report_protocols.py`).

### 3b. ACTIVITY_REPORT — Response to Activity Patterns

**What:** Response to a user's aggregate activity over a time window. Not tied to a
specific artifact — it responds to *patterns*. Three sources: the programmatic fallback
(`AUTOMATIC`), on-demand AI (`LLM`), or admin-written (`HUMAN`). Whoever wrote it, the
subject owns it (Submit & Share arc R11): an admin's report lands in the student's
GradeBook, opens on their detail page ("From <admin>"), and rings their bell
(`ActivityReportWritten` → `activity_report_received`).

**EntityType:** `EntityType.ACTIVITY_REPORT`
**Structural position:** Cross-domain aggregator — sits above the domain backends by design.
Reads across all 6 Activity Domains **and** the Curriculum track (KU mastery, LP progress,
PS progress) in one concurrent MEGA-QUERY round-trip.

**See:** [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) —
canonical taxonomy, all services, API routes, ReportSource table, graph patterns.

---

## Phase 4: RevisedExercise — The Targeted Revision

*A revision request always names an exercise, its teacher is that exercise's named teacher, and
work submitted against it goes to that teacher; nothing edits or deletes a sent revision (ADR-091
N2, N7, N8).*

**What:** A teacher-created revision of an Exercise that addresses specific gaps identified
in `EntryReport`. The teacher creates targeted, revised instructions for a specific
student. The student then submits against the RevisedExercise, receives new feedback, and the
cycle continues indefinitely. This forces a **reflection step** between feedback and
resubmission, making revision pedagogically explicit.

```
Exercise v1 → UserEntry v1 → EntryReport v1
                                   ↓
                             RevisedExercise v2 → UserEntry v2 → EntryReport v2
                                   ↓
                             RevisedExercise v3 → ...
```

**EntityType:** `EntityType.REVISED_EXERCISE`
**Model:** `core/models/exercises/revised_exercise.py` — `RevisedExercise(UserOwnedEntity)` frozen dataclass
**Loop role:** The *refinement* — bridges feedback back into a new exercise, closing the
revision cycle explicitly rather than implicitly.

**Key design:**
- Inherits `UserOwnedEntity` (NOT Curriculum) — needs `user_uid` but not 21 Curriculum fields
- `ContentOrigin.USER_CREATED` — teacher-authored content targeted at a specific student, not shared curriculum
- Teacher-owned, student-targeted (student visibility via `student_uid` field)
- `revision_number` auto-determined per-(exercise, student): `max(existing for the pair) + 1` — never a global per-exercise count (which would number one student's first revision of a shared exercise by the whole classroom's total), and never `len + 1` (which mints duplicate ordinals into gap-numbered chains after deletions), computed by the one writer, the single `create_report_and_revised_exercise` statement, from the student's own revisions (`RevisedExercise(student_uid)`), each asked whether it revises the exercise: the write reads what that student holds, never the exercise's revisions to the rest of the class, and asks the turn-in whether it fulfils the exercise named, found by its uid
- `feedback_points` carries typed `FeedbackPoint` objects (`FeedbackCategory` + free-text detail) — enables pattern tracking across submissions
- `expected_modality` and `submission_uid` resolved by the write from the original Exercise and the entry
- `answer_approved_at` — node state, not a field (`RevisedExercise.NODE_STATE`): the approval's stamp, written on each revision answering the entry it approves by the statement that writes `completed`, under the entry's lock; the state rule's closed arm reads it, so the revision stays closed once that entry is deleted (ADR-040 § A Revision Outlives the Entry It Answers)
- `parent_entity_uid` set to `report_uid` at creation — the EntryReport is the direct derivation parent. Mirror of the `RESPONDS_TO_REPORT` graph edge; makes the chain Python-model-readable without a graph query.

**Graph relationships:**
```cypher
(teacher:User)-[:OWNS]->(re:Entity:RevisedExercise {
    original_exercise_uid: '...',
    report_uid: '...',              // domain-specific field
    parent_entity_uid: '...',       // = report_uid — derivation chain mirror
    submission_uid: '...',
    student_uid: '...',
    revision_number: 2,
    answer_approved_at: datetime    // node state: the approval of the entry it answers
})
(re)-[:RESPONDS_TO_REPORT]->(feedback:Entity:EntryReport)
(re)-[:REVISES_EXERCISE]->(exercise:Entity:Exercise)
(student:User)-[:SHARES_WITH {role: 'student'}]->(re)     // auto-created on creation
(submission:Entity:UserEntry)-[:FULFILLS_EXERCISE]->(exercise)    // root anchor — always
(submission:Entity:UserEntry)-[:FULFILLS_REVISED_EXERCISE]->(re)  // revision pointer
```

**Services:**
```python
services.revised_exercises              # RevisedExerciseService (reads only)
services.teacher_review                 # TeacherReviewService.request_revision() — the one writer
# ^ Creates EntryReport + RevisedExercise in one Neo4j transaction
#   via EntryReportBackend.create_report_and_revised_exercise()
```

**The revision door:** `POST /api/teaching/review/{uid}/revision`, the review page's form.
There is no CRUD block under `/api/revised-exercises`: nothing creates, edits or deletes a
revision there (ADR-091 N2).
**API routes (teacher, reads):** `GET /api/revised-exercises/for-student?student_uid=`,
`GET /api/revised-exercises/chain?exercise_uid=[&student_uid=]` (classroom-scoped: revisions for
students in active groups the requesting teacher owns; an out-of-classroom read is an empty chain, indistinguishable from a nonexistent exercise).
With a student named, the chain is read from the student: held once to the classroom
(`in_classroom`), then his revisions, each asked whether it revises the exercise, so it reads
no more for the exercise's revisions to anyone else. Without one, it reads the exercise's
revisions and asks the classroom for each one's student. No page calls either.
**API routes (student):** `GET /api/revised-exercises/my-revisions` (list targeting current user),
`GET /api/revised-exercises/view?uid=` (its owner, or the student it is addressed to, through
`get_visible_to_user`; absent and not-yours are one 404).
**Event:** `RevisedExerciseCreated` (`revised_exercise.created`) — published on creation.

**Access control:** `TeacherReviewService.request_revision` admits a teacher the entry asks for
feedback — `SUBMITTED_TO_GROUP` an active group the teacher owns, or `SUBMITTED_TO_TEACHER` the
teacher (ADR-088 §2, §9) — and refuses anyone else with one not-found, an ADMIN included. The
exercise comes from the gated detail, never from the form, and must name this teacher
(`REVIEWED_BY`, ADR-091 N8): work with no exercise gets a report only (N7), and another teacher
holding the work through a group is told "Only this exercise's teacher can request a revision."
The review page shows the same sentence in place of the form (`revision_refusal`), and the write
statement re-decides both rules. Teacher-facing *reads* are
scoped beyond the role gate (#887 class): `/chain` to the requesting teacher's classrooms,
`/for-student` to revisions the requesting teacher owns. `/for-student` reads the revisions
addressed to the student and keeps the ones the teacher owns, so it seeks
`RevisedExercise(student_uid)` whatever the teacher owns; no page calls it.

**Student discovery:** the revision write records the student it is addressed to as
`student_uid`, and the reads that give the revision to that student key on it: its search and
its by-uid read (the owner or the addressee, `OWNER_OR_ADDRESSEE`, ADR-085 §2), the student's
list (`my-revisions`, `list_for_student`), and `pending_revised_exercises` on UserContext (read
by `SUBMISSION_STATS_QUERY`, beside the MEGA-QUERY), which `get_ready_to_work_on_today()`
surfaces at Priority 2.3. Each of those reads seeks the schema manager's
`RevisedExercise(student_uid)` index, as the revision page's newer-revision lookup, the
queue's *Waiting for resubmit* view and the approval's stamp seek
`RevisedExercise(submission_uid)` (the entry a revision answers): none reads every revision on
the platform. The exchange thread and the report page
reach it through the student's own entry and report: the thread expands from the entries it
holds to their reports, and from those reports to the revisions answering them. The gate
before a teacher's thread (`exchange_authority`: the student in her classroom, or a feedback
request he filed with her directly, ADR-088 §9) asks the second question of the student's own
entries, each asked whether it went to her, so it reads no more for the requests other
students file with her; the revision page's standing read composes the same gate. The trade
is measured: the question costs what the student owns, most for a student who owns many
entries and filed none with this teacher. Asked by another teacher about a student with forty
revision cycles of his own with someone else, it reads 691 db hits where a pattern entered
from her requests would read 48; where he filed with her before those forty cycles, the
revision page's standing read is 1,953 where it would be 1,376. That pattern grows instead
with every request any student files with her. The `/search` page finds it when its Type is "Revised
exercises": the list of every revision its reader may read (the teacher's own too), each card
naming its state — to do; turned in (the student's own turn-in against it, or a later version
of the revision's exercise handed in after it was sent, sought by the revision's own
`original_exercise_uid` and `created_at`); closed (the revision's own stamp,
`answer_approved_at`, which the approval writes on each revision answering the entry it
approves: its teacher accepted the work instead of waiting for a resubmission) — none read
through the entry the revision answers, so a revision's state outlives that entry's delete
(ADR-040 § A Revision Outlives the Entry It Answers) — and a Progress control narrowing to "To do" or "Turned in"
([SEARCH_ARCHITECTURE § Revised exercises on `/search`](SEARCH_ARCHITECTURE.md#revised-exercises-on-search)).

**A revision's state is one rule** (`build_revision_state`), read in each reader's own statement
and never stored: the card and its Progress choices, the pending revisions (still to do only,
newest first before the cut at five), the review queue's *Waiting for resubmit* view, which
keeps an entry only while the revision answering it is still to do, and the revision page
(`/revised-exercises/detail`), whose standing read composes `build_revision_standing` — the
same arms, yielding the state word and the entry the winning arm matched — so the page
names the state in the card's words for its reader (`REVISION_BADGE`) and links the turn-in,
the newer version or the approved work that state rests on (approved work since deleted is
named, not linked), and the newer revision sent on that turn-in. It offers the student the turn-in the state allows (none once closed, once a newer
revision was sent, or once the exercise is removed) and the teacher none
([ROUTE_MAP § `/gradebook`](../ui/ROUTE_MAP.md#gradebook)); once the exercise is removed it names
no state. The turn-in door admits exactly what the page offers: its write composes the same reads
under the root exercise's turn-in lock and refuses the rest in the student's words, and it refuses
the teacher who sent the revision (ADR-040 § Turning In Against a Revision). The report that asked for the
revision (`/entry-reports/detail`, the student's own read) draws the same in its revision box:
the same standing read, the same badge and lines, and the same turn-in from the one decision
both pages call (`student_turn_in`), so the box and the page it links cannot disagree; the
report's owner read reaches the revision through its `RESPONDS_TO_REPORT` edge. So the student's to-do, the
daily plan and the teacher's Waiting view cannot disagree on a revision: an approval closes one
the student has not turned in against (the review page's Approve "accept[s] the work as it
stands and close[s] the loop"; a turn-in against it comes first in the rule: ADR-040 § Turning
In Against a Revision, the tie), and the student's next work on the exercise, whatever reviewer it asks, turns one in. The write also creates a `SHARES_WITH {role: 'student'}` from the student to the
RevisedExercise, and no read consults it: the Shared page lists user entries and form submissions
only (ADR-088 §1), and no search or by-uid read of a revision consults a share link.
`/api/revised-exercises/for-student` scopes results to revisions owned by the requesting teacher.

---

## Naming

Every node in the chain `Exercise → UserEntry → EntryReport → RevisedExercise → UserEntry → ...` is a noun — object-language, not process-language. Variation *inside* each node lives on enum fields, never on parallel types:

- **`UserEntry`** carries `pipeline: Pipeline` (`NONE`, `TRANSCRIBE`, `TRANSCRIBE_AND_STRUCTURE`, `LLM_SUMMARY`, `EXTRACT_ACTIVITIES`, `TEACHER_REVIEW`, `REFERENCE`, `KNOWLEDGE`) — ADR-054 collapsed `ExerciseSubmission` / `JeInput` / `JeOutput` into this one type.
- **`EntryReport`** carries `processor_type: ReportSource` (`HUMAN`, `LLM`, `HYBRID`, `AUTOMATIC`) and `assessment_outcome: AssessmentOutcome` (`APPROVED`, `NEEDS_REVISION`, `AI_EVALUATED`) — a single report type covers both initial and revision cycles.
- **`RevisedExercise`** is a distinct EntityType because its hierarchy (`UserOwnedEntity` vs. `Curriculum`), ownership (teacher-owned vs. shared), `ContentOrigin` tier (`USER_CREATED` vs. `CURRICULUM`), and feedback typing (`FeedbackPoint[]` vs. plain `instructions`) all diverge from `Exercise`. "Revised" is a past-participle reading as "a kind of exercise" — not a verb phrase. The verb lives on the edge `(RevisedExercise)-[:REVISES_EXERCISE]->(Exercise)`.

**See:** [ENTITY_TYPE_ARCHITECTURE.md § Naming Convention](ENTITY_TYPE_ARCHITECTURE.md#naming-convention) for the rule, the two-part test, and additional worked examples.

---

## How UserContext Feeds the Loop

The Activity Track's data source is `UserContext.build_rich()` — the MEGA-QUERY with the
activity window applied to its six activity sections (one per Activity Domain) plus curriculum state.

```
                       MEGA-QUERY
                           │
                  build_rich(window="30d")
                           │
            ┌──────────────┼──────────────────────┐
            │              │                      │
  context.entities_rich    │    context.knowledge_units_rich
  (6 Activity Domains)     │    context.enrolled_paths_rich
                           │    context.active_path_steps_rich
                           │
              ProgressReportGenerator.generate()
                           │
                ActivityReport (LLM or AUTOMATIC)
```

**One Path Forward:** The loop's data layer is `UserContextBuilder.build_rich()`. There
is no separate activity query layer. Both `ProgressReportGenerator` and
`ActivityReportService` inject `context_builder: UserContextBuilder`.

---

## The ReportSource Discriminator

`ReportSource` distinguishes who produced a report entity — not a separate entity type.
New report sources add `ReportSource` values; they do not create new EntityTypes.

**See:** [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md#reportsource-taxonomy) for the canonical ReportSource table.

**Import:** `from core.models.enums.pipeline import ReportSource`

---

## UI Surface — The PathStep as Learning Loop Anchor

The PathStep detail page (`/explore/ps/{uid}`) is the primary place where students
experience the full learning loop. For authenticated users, three HTMX fragment
endpoints lazy-load into the page:

| Section | Endpoint | What It Shows |
|---|---|---|
| **Exercises** | `GET /learning-loop/ps/{ps_uid}/exercises` | Exercises linked via `HAS_EXERCISE`, each with a pill and an action link: `ExerciseStanding`, read from the learner's newest turn-in by the GradeBook line's own rule (`ExchangeStatus.derive`) — Revision Requested (→ the revision answering it), Feedback Available (→ that turn-in's own report), Submitted (→ the turn-in), Approved (→ the approved work, a turn-in the teacher approved while a revision answers it), In Progress (→ the draft), Not Submitted (→ the Submit page). One statement; the learner's turn-ins are read from whichever end holds fewer edges, her owned nodes or the exercise's turn-ins (`learner_turn_ins_subquery`), so the row reads no more than the smaller of the two. ([ROUTE_MAP § `/library`](../ui/ROUTE_MAP.md#library)) |
| **Submissions & Feedback** | `GET /learning-loop/ps/{ps_uid}/submissions-and-feedback` | One list, "My Submissions": the learner's turn-ins on the step's current exercises (`HAS_EXERCISE` ← `FULFILLS_EXERCISE`, the set the pill reads), wherever each was handed in from, newest first, at most ten per exercise and a line opening the exchange for the rest. Each row stacks the title, the turn-in note, a badge — the exercise's newest turn-in wears the pill's own (`ExerciseStanding.derive`), every other "Earlier version" — with "View Submission →" and "Exchange →", then one plain-text line per report saying what it did ("Asked for a revision", "Approved the work", "AI feedback") with "View Report →". No action of its own: the pill's link is the way on. A removed exercise's turn-ins are not listed. One statement; its first part binds only what the learner owns (the `:User` uid seek, closed by `WITH DISTINCT`), so its cost is bounded by that, whatever the class on the step holds or the planner estimates. (ADR-051 amendment 2026-12-03) |
| **Embedded Forms** | `GET /learning-loop/ps/{ps_uid}/forms` | FormTemplates embedded in this PathStep, with inline submit (`POST /learning-loop/ps/{ps_uid}/forms/{template_uid}/submit`) |

Routes wired in `adapters/inbound/learning_loop_routes.py` (`create_learning_loop_fragment_routes`). Fragment renderers in
`ui/learning_loop/` (shared with Library exercises tab). The `from_ps` parameter rides
the pill's "Submit →" so the Submit page knows which PathStep the student came from,
enabling deterministic Interaction context recording.

**Secondary indexes:** Library (`/library/exercises`) and GradeBook (`/gradebook`)
provide cross-PathStep views of the same data. They remain as supplementary access
points, not the primary learning loop surface.

Unauthenticated visitors see simple exercise links (title + time estimate) without
status pills or submission/feedback sections.

---

## Key Files Reference

| Purpose | File |
|---|---|
| Learning loop UI renderers | `ui/learning_loop/` (`exercise_status.py`, `submissions_section.py`) |
| PS learning loop fragment routes | `adapters/inbound/learning_loop_routes.py` (`create_learning_loop_fragment_routes`) |
| UserEntry UI orchestration (GradeBook sub-factories) | `adapters/inbound/user_entry_routes.py` (`create_user_entry_routes`) |
| PathStep domain model | `core/models/pathways/path_step.py` |
| Mastery + intelligence models | `core/models/pathways/mastery.py` |
| Curriculum progress + journey models | `core/models/pathways/learning_progress.py` |
| SELCategory + LearningLevel enums | `core/models/enums/learning_enums.py` |
| Adaptive curriculum service | `core/services/ps/ps_adaptive_service.py` |
| PathStep mastery service (MASTERED transitions) | `core/services/ps/ps_mastery_service.py` |
| PathStep facade (wires sub-services) | `core/services/ps_service.py` |
| PathStep API routes | `adapters/inbound/path_steps_api.py` |
| Ingestion pipeline | `core/services/ingestion/` |
| Substance philosophy | `docs/architecture/knowledge_substance_philosophy.md` |
| Curriculum grouping patterns (KU / PS / LP) | `docs/architecture/CURRICULUM_GROUPING_PATTERNS.md` |
| RevisedExercise domain model | `core/models/exercises/revised_exercise.py` |
| RevisedExercise service | `core/services/revised_exercises/revised_exercise_service.py` |
| RevisedExercise API routes | `adapters/inbound/revised_exercises_api.py` |

---

## The System Layers

The learning loop is Layer 1 of a 5-layer system. Each layer builds on the ones below:

| Layer | Purpose | Relationship to Loop |
|-------|---------|---------------------|
| 5. Semantics | Embeddings, vector search, meaning | Connects concepts by meaning |
| 4. Knowledge Graph | Neo4j relationships encode everything | The loop generates graph relationships |
| 3. Saved Interactions | Conversations, journals, annotations | Each loop iteration compounds signals |
| 2. ZPD + UserContext | "Where are you?" + "What's next?" | Intelligence makes the loop adaptive |
| **1. Learning Loop** | **Exercise → UserEntry → EntryReport → RevisedExercise** (PathStep anchors, outside the cycle) | **The base — everything serves this** |

See: `docs/user-guides/zpd.md`, `docs/user-guides/learning-loop.md`

---

## See Also

| Document | What It Covers |
|----------|---------------|
| [REPORT_ARCHITECTURE.md](REPORT_ARCHITECTURE.md) | Canonical report reference — all services, APIs, graph patterns, ReportSource taxonomy |
| [ENTITY_TYPE_ARCHITECTURE.md](ENTITY_TYPE_ARCHITECTURE.md) | How the loop fits the Entity Type Architecture |
| [ADR-038: Content Sharing](../decisions/ADR-038-content-sharing-model.md) | Three-level visibility model for submissions |
| [ADR-040: Teacher Exercise Workflow](../decisions/ADR-040-teacher-exercise-workflow.md) | Teacher review queue (its in-app exercise authoring and group assignment superseded by ADR-091) |
| `.claude/skills/learning-loop/SKILL.md` | Developer guide — implementation details, service architecture, anti-patterns |
| `.claude/skills/zpd/SKILL.md` | ZPD intelligence layer — readiness scoring, compound evidence, recommended actions |
