---
title: "Assigned Exercises After ADR-091"
updated: 2026-12-20
status: "deferred — direction ruled 2026-12-15 (both capabilities, associated; by progress and by assignment); the design that builds it is its own session"
registered: "2026-11-15 (bootstrap typing residuals, row 2h-iii)"
ruled: "2026-11-15 — keep it, staged: its test marks the retired shape it seeds, and the meaning is decided on its own; 2026-12-15 — an exercise waiting for a learner and an entry waiting for a report are both wanted and shown together; progress on a step and a teacher's assignment both put an exercise in front of a learner"
trigger: "the design session that answers § Still open for the design (a teacher's assignment amends ADR-091 S4)"
check: "grep -n \"scope: 'assigned'\" adapters/persistence/neo4j/user_context_queries.py — a hit means the section still reads the retired scope"
---

# Assigned Exercises After ADR-091

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

## What it reads

`SUBMISSION_STATS_QUERY` (`adapters/persistence/neo4j/user_context_queries.py`) counts a learner's
**assigned exercises**: exercises with `scope: 'assigned'` shared with a group the learner is a
member of (`(user)-[:MEMBER_OF]->(:Group)<-[:SHARED_WITH_GROUP]-(ex)`). From them it derives three
`UserContext` fields — `assigned_exercise_count`, `completed_exercise_count` (the assigned ones the
learner has turned in) and `unsubmitted_exercises` (up to five not yet turned in, with title and due
date).

## Why it reads nothing

ADR-091 made curriculum the one scope: every exercise is authored in the content vault and its
`scope` is `curriculum` (`ExerciseScope` has no other member), and group assignment (ADR-040) went
with the retired doors. On the live graph when this was registered, all 14 exercises held
`curriculum` and no exercise was shared with a group. So the section matches nothing, and the three
fields are always `0`, `0` and `[]`.

Their one reader is the daily plan: `ExerciseService.get_actionable_exercises_for_user` builds the
plan's exercise suggestions from `unsubmitted_exercises`
(`core/services/user/intelligence/daily_planning.py`), so the daily plan has suggested no exercise
since ADR-091.

## The test that keeps it seeded

`tests/integration/test_user_context_lifted_statements.py` seeds two exercises in the retired scope
so the section has something to count. The graph census refuses the seed — no exercise read can
read `scope: 'assigned'` — so its tests carry `stores_unreadable_value`, naming this file. When the
section is redefined, the seed changes with it and the marker goes.

## What a redefinition decides

What "an exercise waiting for this learner" means when exercises are curriculum. One candidate:
the exercises of the path steps the learner is in progress on that they have not turned in yet
(`HAS_EXERCISE` from an engaged step, no `FULFILLS_EXERCISE` from their entry), due dates read from
the engagement rather than the exercise. Retiring the three fields and the daily plan's reader is
the other way out; it was not taken, under the keep-future-capabilities stance.

## Ruled 2026-12-15: both capabilities, shown together

Two reads were being called by one word.

- **An exercise waiting for a learner**: the exercise is in front of them and they have not turned
  it in. This is the read above, which matches nothing today.
- **An entry waiting for a report**: the learner has turned work in and no report points at it.
  This read is live (`ReportRelationshipService.get_pending_submissions`, over
  `get_pending_entries_raw`). It feeds the "entries awaiting a response" surface and the daily
  plan's awaiting-report slot.

Mike's ruling: "I want both of those capabilities and I think they should be associated with each
other." Asked what puts an exercise in front of a learner (being in progress on its path step, a
teacher's assignment, or both), he answered "both".

What follows from it:

1. **Neither read is retired.** The three `UserContext` fields and the daily plan's reader stay
   staged until the design below builds their replacement. Retiring them is no longer one of the
   ways out.
2. **The two are states of one thing: where an exercise stands for a learner.** A reading of the
   ruling, for the design to confirm: waiting on the learner (not turned in), waiting on the
   teacher (turned in, no report), back with the learner (a report or a revision request has
   arrived), done. The turned-in entry already records which exercise it answers, so one read can
   list a learner's exercises with their state. The teacher's review queue shows the middle state
   from the other side, but by its own rule, which the design has to reconcile (question 10
   below).
3. **Progress puts an exercise in front of a learner.** This is the candidate in
   [§ What a redefinition decides](#what-a-redefinition-decides): the exercises of the path steps
   the learner is in progress on that they have not turned in.
4. **So does a teacher's assignment**, which adds what progress cannot: a due date, and a teacher
   who is expecting the work. ADR-091 S4 removed group assignment, so this half amends ADR-091.
   The amendment is written by the design, not here.

Outside it, and kept: an entry that answers no exercise. A journal entry awaiting a response is
one. A feedback request with no exercise is another: a note sent to its teachers on the
`teacher_review` pipeline names no exercise, and it counts for the daily plan's awaiting-report
slot today. A read keyed by exercise would drop both, so they stay a list of their own or the
design says where they appear. What kind of submission an entry is stays on the entry
(`pipeline`, `modality`).

The older-named report reads in `_user_entry_report_query_mixin.py`
(`get_pending_submissions_raw`, `get_report_summary_raw`, `get_submission_chain_raw`) and their
`submission_types` parameter are left as they are until this design decides their shape
([DTO Tier Retirement, ruling 5](done/dto-tier-retirement.md#rulings-mike-2026-12-15)).

## Still open for the design

The design is its own session. It answers these before anything is built:

1. **What an assignment is, now that every exercise is a vault file.** It relates a group or a
   learner (written in the app) to an exercise (written only by the vault sync). Which side
   authors it? Does an app-side edge onto a curriculum node sit inside ADR-091's one door, the way
   a teacher's reply does, or does the door need amending?
2. **To whom:** a group, one learner, or either.
3. **Who may assign:** the teacher the exercise names (`REVIEWED_BY`), a group's owning teacher,
   either, or an admin. Curriculum has no owner, so an ownership check cannot be the gate.
4. **Which edge:** `SHARED_WITH_GROUP` again, which would give a share link a second meaning, or
   an edge of its own carrying the due date.
5. **One exercise reached two ways.** A learner in progress on a step whose exercise is also
   assigned to their group sees one exercise, not two. Which due date applies, and what "done"
   means for each route.
6. **Where the turn-in goes:** the exercise's named teacher, the group's owning teachers, or
   chosen at assignment.
7. **Where the learner sees it:** the daily plan, the PathStep page, the Submit page, Askesis.
8. **Drafts.** Does an unpublished exercise become readable to the group it is assigned to?
9. **Feedback requests with no exercise.** Where a `teacher_review` entry that names no exercise
   appears once exercises have a standing list (see "Outside it" above).
10. **"Awaiting a report" and "awaiting teacher review" are two rules today.** The learner's
    pending read is entries with no `REPORT_FOR` at all, so an AI report takes an entry off it.
    The teacher's review queue (`_review_queue_tail`) selects by the `teacher_review` pipeline and
    the entry's status, leaves out superseded copies, and only counts reports, so the same entry
    can still be waiting there. The design says which rule "waiting on the teacher" follows, or
    names the two states apart.
11. **What is left in the code for it:** the unreachable curriculum branch of
   `UnifiedSharingService._check_shareable`, kept on 2026-12-13 for this design, and the read
   described at the top of this file.

Read first: [ADR-091](../decisions/ADR-091-one-door-for-curriculum.md) (S3, S4, N4 and its
supersession table), [ADR-053](../decisions/ADR-053-groups-first-class-and-unified-sharing.md) §1,
[ADR-040](../decisions/ADR-040-teacher-exercise-workflow.md),
[ADR-088](../decisions/ADR-088-submit-and-share.md),
[SHARING_PATTERNS.md](../patterns/SHARING_PATTERNS.md).
