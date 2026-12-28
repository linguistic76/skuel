---
title: "Staged Context Fields"
updated: 2026-12-28
status: "staged — 47 UserContext fields are marked where they are declared: 27 listed here with the door each waits on, 11 in the per-domain progress design, 8 held for the exercise and entry design, 1 in the life-path milestones case file"
registered: "2026-12-22 (UserContext fields arc, row 0)"
ruled: "2026-12-22 — Mike, field by field: each field here stays, staged, with the meaning and the door written in its row; the two group lists and the three Activity Report copies stay because groups and reports are to be established"
trigger: "a surface, a reader or a setting named in a row's 'What it waits on' is being built, or a new field is added to UserContext without a writer and a reader"
check: "grep -n 'STAGED' core/services/user/unified_user_context.py — every mark, each naming the file that holds its field"
---

# Staged Context Fields

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

`UserContext` (`core/services/user/unified_user_context.py`) declares fields that are kept for a
capability nothing has built yet. Each carries a `# STAGED:` comment where it is declared, and the
comment names the file that says what the field waits on. This file is that record for 27 of them
and the index to the other 20. The arc that marked them is
[UserContext's Fields — Ledger](done/usercontext-fields.md).

A staged field is one of two kinds:

- **No writer.** Every context holds the field's default. A reader of it reads a constant.
- **Written, no production reader.** The build fills it on every context and no production code
  reads it. Tests may.

Nothing staged is deleted without a ruling. A field that has become easy to write or to read is
built by the door that needs it, not ahead of it.

## How a mark is checked

Delete the field from `UserContext` (and from `RichUserContext` where it is narrowed) in a scratch
worktree and run `mypy .`: each `"UserContext" has no attribute` line is a typed access, exact to
file and line. A field with a writer shows its populator lines; a field with a production reader
shows the reader. On 2026-12-22 the probe of all 47 at once gave 107 attribute sites and 20
keyword sites, the same sites the census of that day recorded for each field.

The probe sees typed accesses. A field read by its name as a string (`getattr`, a list of field
names) is found by searching for the name. On 2026-12-28 all 148 fields were deleted at once and
each name was searched for as well: no unmarked field was found that should carry a mark, and the
47 marks stand ([ledger § Row 9, measured](done/usercontext-fields.md#row-9-measured-2026-12-28-1934)).

## Staged, no writer (8)

| Field | What it waits on |
|---|---|
| `capacity_by_domain` | the capacity design; the user capacity models are staged with it ([Request Models No Door Reads](request-models-no-door-reads.md)) |
| `recommended_daily_tasks` | the capacity design; it holds its declared default, 3 |
| `recommended_daily_events` | the capacity design; it holds its declared default, 2 |
| `preferred_personality` | a setting for how Askesis speaks to a user; no production code reads it, and an Askesis instance holds its own `preferred_guidance_mode` |
| `preferred_tone` | the same setting |
| `preferred_guidance` | the same setting |
| `current_principle_focus` | a principle focus the user sets, as they set the task focus and the goal focus: the `FOCUSES_ON` edge may point at a task or a goal (`FOCUS_KINDS`, `adapters/persistence/neo4j/user_context_queries.py`), not yet at a principle |
| `principle_conflicts` | a reader of a principle's stored `conflicting_principles` and of the `CONFLICTS_WITH_PRINCIPLE` edge between two principles (the edge of that type from a choice is a different fact, counted by `decisions_against_principles`, which is written) |

Three readings of 2026-12-22 were confirmed by Mike the same day: the fields stay staged, and each
is his to adjust later. They cover `current_principle_focus`, the three Askesis preferences, and
the three Activity Report copies below: see the ledger's
[§ Three readings](done/usercontext-fields.md#three-readings-of-his-answers-confirmed).

## Staged, written and unread (19)

"What its read costs" is the part of a build that exists for the field alone. It is read from the
statements, not timed.

| Field | Depth | What it waits on | What its read costs per build |
|---|---|---|---|
| `user_groups` | both | the daily plan, Insights or Askesis knowing a learner's groups | one statement of its own (`fetch_user_groups`), shared by the two lists and read by nothing else: a round trip after the consolidated statement at standard depth, one more statement in the gather at rich depth |
| `teacher_groups` | both | the same | the same statement; it counts each owned group's members |
| `ku_view_counts` | both | a recently-viewed or my-context surface | one match over the user's `VIEWED` edges. At rich depth the same rows build the Ku window of `entities_rich`, which is read; at standard depth the match feeds only these three |
| `ku_time_spent_seconds` | both | the same surface | the same match |
| `recently_viewed_ku_uids` | both | the same surface | the same match, sorted in Python, ten kept |
| `ku_marked_as_read_uids` | both | the same surface | one match over `MARKED_AS_READ` in the knowledge statement and in the consolidated statement, feeding only this field |
| `ku_bookmarked_uids` | both | the same surface | one match over `BOOKMARKED` in the same two statements, feeding only this field |
| `mastery_confidence_scores` | rich | a reader that weighs mastery by its confidence | one key on the mastery row the knowledge statement already returns |
| `task_dependencies` | rich | a surface that explains why a task is blocked | none: derived in Python from each rich task's dependencies, which the build reads to derive the blocked tasks |
| `goal_knowledge_mastered` | rich | the goal dashboard's learning contribution | none: derived in Python from `goal_knowledge_required` and `mastered_knowledge_uids`, both read |
| `goal_completion_from_graph` | rich | the same | none: the same derivation, as a share |
| `habit_prerequisites` | rich | no door named yet | one match and one pattern comprehension over prerequisite habits in the habits statement; the rich habit item carries the same list |
| `cross_domain_insights` | rich | Askesis, the hub methods' second door ([Askesis Intelligence Doors](askesis-intelligence-doors.md)) | one match over the user's `HAS_INSIGHT` edges in the learner-state statement, ten rows kept, feeding only this field |
| `latest_activity_report_generated_at` | both | a reader that reasons over the latest Activity Report | one key on the latest-report row both statements return for the uid and the period, which are read |
| `latest_activity_report_content` | both | the same reader | one key on the same row: the report's whole text rides on every context (3,126 characters for the one live user with a report, 2026-12-22) |
| `latest_activity_report_user_annotation` | both | the same reader | one key on the same row |
| `principle_guided_choice_counts` | rich | a profile, Insights or Askesis reader of a principle's guided choices | the per-principle tally in the principle-choice-outcomes statement (two matches and the outcome tally), feeding only these two; the same statement's counts over the user's choices feed `principle_integration_score` and the two decision counts, which are read |
| `principle_choice_satisfaction_avg` | rich | the same reader | the same tally |
| `recent_principle_aligned_choices` | rich | the same reader | none: a Python projection of the guided choices each rich principle item carries |

The last three are read through accessors on the class (`get_…` and `…_or_empty`). No production
code calls one. The three `…_or_empty` accessors are registered as staged in
`scripts/detect_bloat.py` (`PLANNED_METHODS`, the `_USER_PRINCIPLE_INTEGRATION` entry), which names
the same door.

## Held elsewhere (20)

| Fields | Where |
|---|---|
| `overall_progress`, `domain_progress`, `velocity_by_domain`, `acceleration_by_domain`, `learning_velocity_by_domain`, `principle_alignment_by_domain`, `time_invested_hours_by_domain`, `time_invested_this_week`, `time_invested_this_month`, `consistency_by_domain`, `overall_consistency_score` | [Per-Domain Progress Design](per-domain-progress-design.md) |
| `total_submission_count`, `submissions_in_window`, `last_submission_date`, `feedback_received_count`, `feedback_in_window`, `pending_feedback_count` | [Assigned Exercises After ADR-091](assigned-exercises-after-adr-091.md): the design of an entry waiting for a report |
| `assigned_exercise_count`, `completed_exercise_count` | the same file: the design of an exercise waiting for a learner |
| `life_path_milestones` | [Life-Path Milestones](life-path-milestones.md) |

The eight counters are written by the rich build from the submission-stats statement, which also
returns the two exercise lists the daily plan reads. Two of its matches (the user's entries, and
the reports on them) feed only the six submission counters; the assigned-exercise match feeds the
two exercise counters and the list of exercises not yet turned in. No production code reads a
counter.

## A new field

A field added to `UserContext` has a writer at every depth its readers read at, and a production
reader, in the change that adds it. One that cannot yet have both is marked `# STAGED:` where it
is declared and gets a row here saying what it waits on.
