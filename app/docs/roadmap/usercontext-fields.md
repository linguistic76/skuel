---
title: "UserContext's Fields: Each Has a Writer and a Reader, or Says It Is Staged — Ledger"
updated: 2026-12-22
status: "open — rows 0 and 1 done (#1896, #1897); row 2 next"
registered: 2026-12-22
---

# UserContext's Fields: Each Has a Writer and a Reader, or Says It Is Staged — Ledger

**Status:** open. Row 2 is next. One pull request per row
([Working Through an Arc](../development/ARC_WORKFLOW.md)).
**Measured on:** `main` at `8c9f7fc15`, 2026-12-22, and the live graph the same day (read-only).
Every figure below is dated and is a hypothesis: re-measure it before relying on it.

## Why this arc exists

`UserContext` (`core/services/user/unified_user_context.py`) is the one object every
intelligence service reads to understand a user. The over-engineering review of 2026-12-15
counted its fields and guessed that about 45 had no reader. The census of 2026-12-22 found
something larger: 28 fields that production code reads and nothing writes. Each of their 85
read sites gets the field's default for every user, so the Goals card says "0 at risk", the
Insights header says "No current focus set", the workload score counts no habit, and Askesis
never sees a learner as blocked.

A declared field reads as populated to whoever writes the next reader. This arc leaves every
field in one of three states: it has a writer and a reader, or it is marked staged where it is
declared and names what it waits on, or it is gone.

It is the fourth item of the review, after the values page
([VALUES.md](../design-principles/VALUES.md)), the DTO tier
([its ledger](done/dto-tier-retirement.md)) and the Entity base
([its ledger](done/entity-base.md)).

## The rulings

| When | Mike's ruling |
|---|---|
| 2026-10-08 | Standing: staged by default; retire only on a record that it failed or a named, populated improved means. |
| 2026-11-05 | The user capacity models stay staged. |
| 2026-12-13 | The assigned-exercise read and the context fields it feeds are held until he rules on assigning an exercise to a group. |
| 2026-12-22 | The two group lists stay: "I want to establish 'groups' as part of this app." He also wants reports established. |
| 2026-12-22 | Per-domain progress, velocity and time: "Designed or staged to be designed in the future." |
| 2026-12-22 | A page that shows a writer-less field's default keeps showing it: "it helps me to recognize the work that needs to be done. Any user of the app knows the app is in development." |
| 2026-12-22 | A choice is "against" a principle when it "does something or has the effect of dishonouring a held principle". `decisions_against_principles` stays and gets a writer and a door (row 6b). |
| 2026-12-22 | The worksheet, field by field: each definition in [§ Every field that is not already live](#every-field-that-is-not-already-live) is his "yes" to the meaning written there, or his "unnecessary". |
| 2026-12-22 | `this_week_task_uids` and `completed_path_uids` are written as ruled, not staged, though their only production reader is the profile-hub stats, which no route reaches. |
| 2026-12-22 | The three readings below stand: what the ledger had for them "was fine for now and we can adjust in future". |

### Three readings of his answers, confirmed

His answer was "yes" where the question offered two branches, and each was taken the conservative
way. He confirmed all three on 2026-12-22: the fields stay staged, and each is his to adjust later.

1. `current_principle_focus` stays, staged (the question said: keep it staged if focus is one
   idea across task, goal and principle).
2. The three Askesis speaking preferences stay, staged.
3. The three copies of the latest Activity Report (its end date, text and annotation) were asked
   about and not ruled. They stay, staged.

## How it was measured

Every field but `user_uid` was deleted from `UserContext` and `RichUserContext` in a scratch
worktree and `mypy .` run: each `"UserContext" has no attribute` line is a typed access, exact
to file and line (1,225 of them, and 283 keyword errors). That list was joined with an AST
census of every attribute access, keyword argument and string constant naming a field, which
says read or write. No production receiver named like a context is untyped. The `getattr`
reads were checked by hand: the two check-in maps (perception intelligence), three life-path
fields, `completed_<domain>_uids`, `knowledge_mastery`, `active_goal_uids`, and the six
knowledge-channel maps the substance channels name by string. No code reads the whole object.
The callers of the class's own methods were counted the same way, because twelve fields are
read only through one of them. Each of the three users' rich contexts was then built on the
live graph, read-only: no writer-less field holds anything but its default.

A row repeats the type probe for its own fields before it edits: delete the field, run mypy,
read the list.

## Measured, 2026-12-22

161 fields.

| Class | Count |
|---|---|
| A writer and a production reader | 75 |
| Written, read only inside the build (`mastery_timestamps`, `task_blockers`) | 2 |
| Read in production, written by nothing | 28 |
| Written on every build, read by no production code | 34 |
| No writer and no reader | 22 |

What the rulings make of the 84 that are not live:

| Outcome | Count |
|---|---|
| Deleted | 15 |
| Given a writer | 19 |
| Staged, marked where declared | 39 |
| Held for a design already owed | 8 |
| Identity, kept (`username`, `email`, `user_role`: copied off the User the build holds) | 3 |

When the arc ends the class holds 146 fields: 94 with a writer and a reader, 2 internal, 47
staged or held, 3 identity.

## Every field that is not already live

"What it holds" is the meaning Mike ruled on 2026-12-22. A row may not change one; a row that
finds a meaning cannot be built as written stops and asks.

### Deleted (15)

| Field | Production read sites | Row | Why |
|---|---|---|---|
| `scheduled_event_uids` | 0 | 1 | the same list as `upcoming_event_uids` |
| `learning_path_step_uids` | 0 | 1 | the same set as `current_ps_uids` |
| `session_id` | 0 | 1 | one context is cached per user and shared by all their sessions |
| `session_start` | 0 | 1 | one context is cached per user and shared by all their sessions |
| `last_activity` | 0 | 1 | one context is cached per user and shared by all their sessions |
| `task_progress` | 0 | 1 | a task stores no percentage |
| `needs_review` | 0 | 1 | `concepts_needing_review` answers it |
| `choice_outcomes` | 0 | 1 | a reader takes the outcome from the choice the rich context carries |
| `goal_milestones_completed` | 0 | 1 | a reader takes the milestones from the goal the rich context carries |
| `prerequisite_counts` | 0 | 1 | the size of each set in `ku_prerequisites` |
| `task_goal_associations` | 0 | 1 | `tasks_by_goal`, turned around |
| `goal_supporting_tasks` | 0 | 1 | `tasks_by_goal`, read from the goal's side over a wider window ([§ Row 1, measured](#row-1-measured-2026-12-22-1897), 1) |
| `current_energy_level` | 6 | 2 | ruled unnecessary; the schedule keeps its guess from the time of day and the workload |
| `event_attendance` | 1 | 2 | no attendance quality is stored; "attended" is the count of completed events |
| `milestone_tasks` | 1 | 2 | no task carries a milestone mark; milestones belong to goals |

### Given a writer (19)

| Field | Production read sites | Row | What it holds |
|---|---|---|---|
| `daily_habits` | 3 | 3 | active habits whose recurrence is daily, weekdays or weekends |
| `weekly_habits` | 1 | 3 | active habits whose recurrence is weekly or every two weeks |
| `keystone_habits` | 9 | 3 | active habits marked as identity habits |
| `is_blocked` | 6 | 4 | true when `blocked_knowledge_uids` is not empty |
| `is_overwhelmed` | 3 | 4 | true when the workload score is 1.0 or more |
| `goal_deadlines` | 2 | 5 | each active goal's target date |
| `at_risk_goals` | 4 | 5 | an active goal with a target date whose progress is behind the share of its time already used, or whose date has passed |
| `task_priorities` | 1 | 5 | each open task's priority as a number from 0 to 1 |
| `this_week_task_uids` | 1 | 5 | tasks due from Monday to Sunday of the current week, the user's zone |
| `recurring_event_uids` | 1 | 6 | upcoming events that repeat |
| `missed_event_uids` | 2 | 6 | an event dated before today (the user's zone) and within the last 7 days, not completed and not cancelled |
| `resolved_choice_uids` | 2 | 6 | the user's choices that have been decided |
| `decisions_aligned_with_principles` | 3 | 6 | the count of the user's choices that one of their principles informs |
| `decisions_against_principles` | 2 | 6b | the count of the user's choices marked as dishonouring one of their principles |
| `recently_mastered_uids` | 2 | 7 | knowledge mastered inside the context's window |
| `completed_path_uids` | 1 | 7 | learning paths whose enrollment is marked completed |
| `current_learning_path_uid` | 8 | 7 | the enrolled, uncompleted path holding the step most recently put in progress; with none, the most recently enrolled |
| `current_task_focus` | 4 | 8 | a task the user marks as their focus, one at a time, cleared when it is completed |
| `primary_goal_focus` | 9 | 8 | a goal the user marks as primary, one at a time |

### Staged (39)

Each is marked `# STAGED:` where it is declared. The register is
[Staged Context Fields](staged-context-fields.md); the eleven that wait on the per-domain progress
design are in [Per-Domain Progress Design](per-domain-progress-design.md).

| Field | Written today | Production read sites | What it waits on |
|---|---|---|---|
| `domain_progress` | no | 2 | the per-domain progress design |
| `velocity_by_domain` | no | 1 | the per-domain progress design |
| `acceleration_by_domain` | no | 0 | the per-domain progress design |
| `learning_velocity_by_domain` | no | 0 direct; 5 through `calculate_learning_velocity()` | the per-domain progress design |
| `principle_alignment_by_domain` | no | 6 | the per-domain progress design |
| `time_invested_hours_by_domain` | no | 2 | the per-domain progress design |
| `time_invested_this_week` | no | 0 | the per-domain progress design |
| `time_invested_this_month` | no | 0 | the per-domain progress design |
| `consistency_by_domain` | no | 0 | the per-domain progress design |
| `overall_consistency_score` | no | 0 | the per-domain progress design |
| `overall_progress` | yes | 0 | the per-domain progress design |
| `capacity_by_domain` | no | 0 | the capacity design (the user capacity models are staged with it) |
| `recommended_daily_tasks` | no | 0 | the capacity design (the user capacity models are staged with it) |
| `recommended_daily_events` | no | 0 | the capacity design (the user capacity models are staged with it) |
| `preferred_personality` | no | 0 | three settings for how Askesis speaks to a user |
| `preferred_tone` | no | 0 | three settings for how Askesis speaks to a user |
| `preferred_guidance` | no | 0 | three settings for how Askesis speaks to a user |
| `current_principle_focus` | no | 0 | a principle focus, after the task and goal focus of row 8 |
| `principle_conflicts` | no | 0 | a reader of the stored `conflicting_principles` and `CONFLICTS_WITH_PRINCIPLE` |
| `life_path_milestones` | no | 2 | its own case file (ruled 2026-10-09) |
| `user_groups` | yes | 0 | the daily plan, Insights or Askesis knowing a learner's groups (kept: groups are to be established) |
| `teacher_groups` | yes | 0 | the daily plan, Insights or Askesis knowing a learner's groups (kept: groups are to be established) |
| `ku_view_counts` | yes | 0 | a recently-viewed or my-context surface |
| `ku_time_spent_seconds` | yes | 0 | a recently-viewed or my-context surface |
| `recently_viewed_ku_uids` | yes | 0 | a recently-viewed or my-context surface |
| `ku_marked_as_read_uids` | yes | 0 | a recently-viewed or my-context surface |
| `ku_bookmarked_uids` | yes | 0 | a recently-viewed or my-context surface |
| `mastery_confidence_scores` | yes | 0 | a reader that weighs mastery by its confidence |
| `task_dependencies` | yes | 0 | explaining why a task is blocked |
| `goal_knowledge_mastered` | yes | 0 | the goal dashboard's learning contribution |
| `goal_completion_from_graph` | yes | 0 | the goal dashboard's learning contribution |
| `habit_prerequisites` | yes | 0 | no door named yet |
| `cross_domain_insights` | yes | 0 | Askesis (the hub methods' second door) |
| `latest_activity_report_generated_at` | yes | 0 | a reader that reasons over the latest Activity Report (kept: reports are to be established) |
| `latest_activity_report_content` | yes | 0 | a reader that reasons over the latest Activity Report (kept: reports are to be established) |
| `latest_activity_report_user_annotation` | yes | 0 | a reader that reasons over the latest Activity Report (kept: reports are to be established) |
| `principle_guided_choice_counts` | yes | 0; its accessors have no production caller | already registered as staged through their `_or_empty` accessors |
| `principle_choice_satisfaction_avg` | yes | 0; its accessors have no production caller | already registered as staged through their `_or_empty` accessors |
| `recent_principle_aligned_choices` | yes | 0; its accessors have no production caller | already registered as staged through their `_or_empty` accessors |

### Held for a design already owed (8)

Each is marked `# STAGED:` too, naming
[Assigned Exercises After ADR-091](assigned-exercises-after-adr-091.md), which holds both designs.

| Field | Written today | Production read sites | What it waits on |
|---|---|---|---|
| `total_submission_count` | yes | 0 | the design of an entry waiting for a report |
| `submissions_in_window` | yes | 0 | the design of an entry waiting for a report |
| `last_submission_date` | yes | 0 | the design of an entry waiting for a report |
| `feedback_received_count` | yes | 0 | the design of an entry waiting for a report |
| `feedback_in_window` | yes | 0 | the design of an entry waiting for a report |
| `pending_feedback_count` | yes | 0 | the design of an entry waiting for a report |
| `assigned_exercise_count` | yes | 0 | the assigned-exercise design (held 2026-12-13) |
| `completed_exercise_count` | yes | 0 | the assigned-exercise design (held 2026-12-13) |

## The rows

| Row | What | Scope | Waits on | Status |
|---|---|---|---|---|
| 0 | The ledger, and the staged marks | This ledger is tracked. Each of the 47 staged or held fields carries a `# STAGED:` comment naming the roadmap file that says what it waits on. Two case files are written: the staged context fields with the door each waits on, and the per-domain progress design. The class docstring stops saying every field is populated. No behaviour changes. | nothing | done #1896 |
| 1 | The fields nothing reads are deleted | The twelve with no production reader: the declaration, the populator line, the extractor's computation and the statement key that feed only it, and the tests that only read it back. | nothing | done #1897 |
| 2 | Three fields with readers are deleted | `current_energy_level` (the schedule keeps its guess; the context APIs drop the key), `event_attendance` ("attended" is the count of completed events), `milestone_tasks` (and the contextual task's `is_milestone` if nothing else sets it). | nothing | open |
| 3 | Habits by cadence, and keystone habits | `daily_habits`, `weekly_habits`, `keystone_habits` are written at every depth their readers read at. The workload score starts counting daily habits: measured before and after on the live users. | nothing | open |
| 4 | Blocked and overwhelmed | `is_blocked` and `is_overwhelmed` are derived where the workload score is. After row 3, because row 3 changes the score. | row 3 | open |
| 5 | Goals and tasks | `goal_deadlines`, `at_risk_goals` (one rule, which `assess_goal_risk` and `identify_risk_factors` then read), `task_priorities`, `this_week_task_uids`. The last one's only reader is the profile-hub stats, which no route reaches ([§ Row 0, measured](#row-0-measured-2026-12-22-1896), 5): it is written as ruled, not staged (ruled 2026-12-22). | nothing | open |
| 6 | Events, choices and aligned decisions | `recurring_event_uids`, `missed_event_uids`, `resolved_choice_uids` and `decisions_aligned_with_principles` are written. | nothing | open |
| 6b | A choice that dishonours a principle | The fact is `(Choice)-[:CONFLICTS_WITH_PRINCIPLE]->(Principle)`: the edge is already named, one statement already counts it (the choice signals' conflict count, always 0 today: [registered residual 17](activity-links-registered-residuals.md)), and no door writes it. This row gives a choice the door (beside the one that records a principle informing it) and the control on the choice's page, writes `decisions_against_principles` as the count of the user's choices carrying the edge to a principle they own, and strikes residuals 12 and 17. A short design goes to Mike first: when the mark can be made (at the decision, after the outcome, both), whether one choice may honour and dishonour the same principle, and where the control sits. | the design | open |
| 7 | Learning | `recently_mastered_uids`, `completed_path_uids`, `current_learning_path_uid`. `completed_path_uids` has its only reader in the profile-hub stats, which no route reaches ([§ Row 0, measured](#row-0-measured-2026-12-22-1896), 5): it is written as ruled, not staged (ruled 2026-12-22). | nothing | open |
| 8 | Focus | `current_task_focus` and `primary_goal_focus`: where the choice is stored on the user, one action on a task and one on a goal, the task focus cleared when the task is completed. A short design goes to Mike first (stored as a property or as an edge; where each action sits), and the pages are looked at with him at 375px. | the design | open |
| 9 | The record | `UNIFIED_USER_ARCHITECTURE.md`, `USER_CONTEXT_INTELLIGENCE.md`, the skill and CLAUDE.md say what the class now is; the class's two docstrings stop pointing at this ledger; this ledger moves to `done/`. | rows 0 to 8, 6b | open |

Rules every row keeps:

- **A field's writer runs at every depth its readers read at.** The standard build and the rich
  build are two statement sets; a reader that takes a standard context must not see the default.
  The row's census lists each reader's depth.
- **A new read is a new registry entry or a key on a row already read,** never a section
  appended to a statement (the plan-cache guard measures the edge).
- **A row that makes a page show a new number** says what each of the three live users will see,
  before and after.
- **Nothing staged is deleted.** A row that finds a staged field has become easy to write leaves
  it and files the find.
- **A row that writes or deletes a field takes the words "Nothing writes" off its comment.** Row 0
  put them on eight fields that have no writer and are not staged.

## Row 0, measured (2026-12-22, #1896)

`main` had not moved from `8c9f7fc15`.

- **The type probe, repeated for the 47 staged or held fields at once:** 107 attribute sites and
  20 keyword sites, and for every field the same sites the census recorded, to file and line. No
  field has gained a production reader or lost its writer. A scan for the 47 names as string
  constants in production code found only the build's own statements and the populator.
- **The marks:** 20 `# STAGED:` comments cover the 47 fields and no other. 27 name
  [Staged Context Fields](staged-context-fields.md), 11 name
  [Per-Domain Progress Design](per-domain-progress-design.md), 8 name
  [Assigned Exercises After ADR-091](assigned-exercises-after-adr-091.md) and
  `life_path_milestones` keeps its own file. A mark covers the declarations that follow it up to
  the next blank line.
- **No behaviour changed:** with docstrings set aside, the module's syntax tree is the one `main`
  holds.

Where the census differs from this ledger as it was written:

1. `learning_velocity_by_domain` was listed with no production read site. It has none directly
   and five through `calculate_learning_velocity()`, all in Askesis. One of them sets
   `stagnation_risk` to 0.8 for every user, because the velocity is always 0.0. The table above
   and the per-domain case file now say so.
2. The class docstring did not say every field is populated; its line was a rule about which
   fields may be mutated. What was false: the module docstring's "Full depth by default (no
   complexity of multiple depths)", and the latest-report block's "Intelligence services use these
   fields" (two of the five are read). Both docstrings now say that a declared field is not always
   a written one and where each kind is listed.
3. Eight fields that have no writer and are not staged carried a comment saying what they hold
   (`scheduled_event_uids`, `at_risk_goals`, `learning_path_step_uids`, `recently_mastered_uids`,
   `resolved_choice_uids`, `is_overwhelmed`, `is_blocked`, `needs_review`). Each comment now says
   that nothing writes the field. No other comment on a field a later row writes or deletes was
   touched.
4. The six submission counters name the assigned-exercises case file, not the staged-fields one:
   that file holds the design of an entry waiting for a report.
5. A production read site is not always a door. Every read in `core/services/user_stats_types.py`
   belongs to the profile-hub stats (`ProfileHubData`), built by
   `UserStatsAggregator.get_profile_hub_data`, which no route calls; whether that stack gets a
   door or is deleted is an open ruling
   ([Tasks+ / One-Chrome Follow-ons](tasks-plus-follow-ons.md), the doorless-surfaces census).
   Three fields have their only production reader there: `this_week_task_uids` (row 5),
   `completed_path_uids` (row 7) and `event_attendance` (row 2, deleted). So no user sees "0 paths
   completed" or "0 of this week's tasks" today. Rows 5 and 7 say so in the table above: the two
   fields' meanings are ruled, and each is written by its row, not staged until that stack has a
   door (ruled 2026-12-22).

**Lesson:** a table of read sites counts a field's direct readers. A field read only through one
of the class's own methods looks unread in it, and the method's callers are where its default
reaches a user.

## Row 1, measured (2026-12-22, #1897)

`main` was at `751103806`.

- **The type probe, repeated for the twelve at once:** six typed accesses in three files: the
  three populator writes (`task_goal_associations`, `goal_supporting_tasks`,
  `prerequisite_counts`) and three reads in two integration tests. No production reader. A
  control, a field with known readers stripped beside the twelve, showed its readers. A scan of
  the tracked Python for the twelve names as string constants, keyword arguments and
  computed-name `getattr` found the same sites and no other read: every other `session_id`,
  `last_activity` and `needs_review` is the conversation session, an enum value, or a method or
  field of another class. No test builds a context with one of the twelve or sets one on a mock.
- **The class holds 149 fields.** The 20 `# STAGED:` marks cover the same 47.
- **The statement keys:**

  | Key | Statement | Outcome | Why |
  |---|---|---|---|
  | `contributing_tasks` on a goal item | tasks and goals | removed, with the match that collected it | the extractor's computation of `goal_supporting_tasks` was its only reader. The goal services' `contributing_tasks` is their cross-context read, another statement. |
  | `contributing_goals` on a task item | tasks and goals | kept | `tasks_by_goal` is built from it, and the progress report reads it |
  | `prerequisites` on a knowledge item | knowledge | kept | `ku_prerequisites` is built from it; `prerequisite_counts` had no key of its own, it was the size of each set |

- **The tests:** the pin of `prerequisite_counts` moved onto `ku_prerequisites`, the sets
  themselves. Two reads of `task_goal_associations` were deleted: the exact pin of `tasks_by_goal`
  and of the task item's `contributing_goals` beside each holds the same fact. One
  `"contributing_tasks" in` a goal item was deleted, and the exact pin of the goal item in the
  merged map lost the key, so it now fails if the key comes back. Each moved pin was made to fail
  once by a change to the source.
- **No reader sees a difference:** each of the three live users' rich contexts was built
  read-only before the change and after it. Every surviving field but `last_refresh` (the
  build's clock), 148 of them, is equal by exact value, and the two live goal items differ only
  by the removed key. Before the change each of the twelve held its default for every live
  user: the three the build wrote were empty maps.

Where the census differs from this ledger as it was written:

1. `goal_supporting_tasks` was not exactly `tasks_by_goal` read from the goal's side. It was
   collected by the goal's own match, so it held every task of the user's linked to a goal in
   the goal window, whatever the task's age; `tasks_by_goal` is built from the task items, so it
   holds only tasks inside the task window (open, or touched since the window's start). Nothing
   read the wider map. The Deleted table's cell now says so.
2. The row named the tests that read a deleted field. Two more read the removed statement key:
   the exact pin of the goal item in the statement-equivalence test and a key check in
   `tests/integration/test_rich_user_context_pattern.py`.
3. Two banners in the class file named what a deleted field held: block 1 was "Identity &
   session" and the goal block "Outcomes and milestones". The goal block holds no milestone
   field now; a reader takes milestones from the goal the rich context carries.
4. Of the eight comments row 0 marked "Nothing writes", three went with their fields. Five
   remain, on `at_risk_goals`, `recently_mastered_uids`, `resolved_choice_uids`, `is_overwhelmed`
   and `is_blocked`, each for the row that writes it.

**Lesson:** "the same as" in a deletion table is a claim about reach as well as shape. Two maps
of one edge are equal only where the two matches that fill them have the same window; read both
predicates before a row leans on one field standing in for another.

## Left out, on purpose

- The per-domain progress block's design ([its case file](per-domain-progress-design.md)), the
  capacity design, and how Askesis speaks to a user: each staged, each its own later decision.
- The six submission counters and the two assigned-exercise counters: held for the designs
  already owed ([assigned exercises after ADR-091](assigned-exercises-after-adr-091.md)).
- `life_path_milestones`: [its own case file](life-path-milestones.md).
- A check that every context field has a writer. A new test is machinery and is asked the four
  questions; the type probe is repeatable by hand, and the arc ends with no writer-less field
  that is not marked. Raised again only if one reappears.
- The 39 methods on the class. Five accessors have no production caller and no registration;
  they are filed, not built.
