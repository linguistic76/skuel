---
title: "UserContext's Fields: Each Has a Writer and a Reader, or Says It Is Staged — Ledger"
updated: 2026-12-29
status: "done 2026-12-29 — rows 0 to 9 with 4a, 4b and 6b, and the changes made between them (#1896–#1926, #1930–#1934); three small changes ruled for after the arc are named in § What the arc leaves"
registered: 2026-12-22
---

# UserContext's Fields: Each Has a Writer and a Reader, or Says It Is Staged — Ledger

**Status:** DONE, 2026-12-29. Mike ruled the fields one by one on 2026-12-22; one pull request per
row ([Working Through an Arc](../../development/ARC_WORKFLOW.md)), and one for each change made between
the rows and after them: #1896 to #1926 and #1930 to #1934. [§ What the arc leaves](#what-the-arc-leaves) says what
the class is now, what a learner sees that they did not, and what waits.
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
([VALUES.md](../../design-principles/VALUES.md)), the DTO tier
([its ledger](dto-tier-retirement.md)) and the Entity base
([its ledger](entity-base.md)).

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
| 2026-12-22 | To the two questions row 3 raised: "Let's go with your recommendations for the two questions." The first: row 3 stands as ruled, a daily habit is an item in the workload score, and what the score counts is settled in its own row (4a), which measures two candidates and brings him one recommendation before anything is built. |
| 2026-12-22 | The second, by the same answer: the daily plan and the schedule offer a habit only when it is due today and not already done today, by the calendar's own rule (row 4b). |
| 2026-12-22 | To row 4a's one recommendation: "Yes build it as recommended." The workload score stays as row 3 left it. The schedule's free minutes are the horizon less the calendar's events, capped at the day's minutes: the score takes no share of them. The summary's "overloaded" alert is deleted. The alert line Askesis hands the model at a score of 1.0 reads "Workload at daily capacity". |
| 2026-12-22 | To "Should 'blocked' leave out knowledge the learner has already mastered? I recommend yes, as a small PR of its own.": "Go with your recommendation." A learner is blocked by what stands between them and something they are still learning, so a Ku they have mastered is not blocked, whatever its prerequisites. Built between rows 4a and 5 (#1905): `UserContext.unmet_prerequisites_by_ku` leaves a mastered Ku out, and the blocked set, `is_blocked` and each reader of the three follow it ([§ Row 4, measured](#row-4-measured-2026-12-22-1900), "Blocked leaves out mastered knowledge"). |
| 2026-12-23 | To "Should opening an Analytics view save a report file?": "As per your recommendation." A page view writes nothing; a report is saved when the learner asks for one. Built between rows 6 and 7 (#1911): the view door reads and saves nothing ([§ Row 6, measured](#row-6-measured-2026-12-23-1908), "An Analytics page view writes no report file"). The door by which a learner asks, the three milestone handlers' files and the files already on disk were ruled the same day (the row after next). |
| 2026-12-23 | To "what should 'in the period' mean on the Analytics page": ""in the period" would show someting that has started and does not have an end date ie it is "ongoing." For example, for something ongoing the start date is relevant, the end date isn't. "in the period" doesn't show something something that is undated. ie doesn't have any meaning for somethign undated." Built between rows 6 and 7 (#1912): a thing is in a period when its life overlaps it, one rule in `core/services/analytics/period.py` ([§ Row 6, measured](#row-6-measured-2026-12-23-1908), "What 'in the period' means on the Analytics page"). His words settle the ongoing thing and the undated thing; what the entry lists as the arc's readings (a thing with an end date, a finished thing, in play, the made-day start, carried forward past its end date) he confirmed the same day (the next row). On a choice's "Reviewed": a review is attention paid on a date, with notes kept as a log on the choice. `Choice` holds no such log, so the "Reviewed" figure is removed and waits for one. The log and the figure were built in #1921 ([§ The choice review log, measured](#the-choice-review-log-measured-2026-12-24-1921)). |
| 2026-12-23 | To five recommendations put to him together, the tenth to the fourteenth questions of this arc: "Let's go with your recommendations for Q10 to Q14". In words. A learner asks for a report by downloading it: a "Download .md" link on the Analytics result card answers the report as a file, computed at the request and written nowhere on the server, so "saved" means saved on the learner's own machine or in their vault. The three milestone handlers stop generating and saving until a milestone report has a place its learner can open; the handlers and their subscriptions stay, registered as staged. The report files already on disk are removed: the three folders of old report files (`goals/`, `tasks/`, `habits/`) were deleted from his laptop on his word the same day, and `data/reports/user_admin/` stays. The "in the period" rule stands as built in #1912, each of the arc's readings of his words included, and with them the carried-forward case: a thing past its planned end and still open is in every period from its beginning on. Built between rows 7 and 8 (#1915): [§ Analytics: a report is downloaded, a milestone saves none, measured](#analytics-a-report-is-downloaded-a-milestone-saves-none-measured-2026-12-24-1915). |
| 2026-12-23 | To "one meaning of mastered: mastered = holds a MASTERED edge, in progress = holds an IN_PROGRESS edge, at both depths; a small PR of its own after row 7" (the fifteenth question put to him in this arc): "Go with your recommendation for Q15". Mastered is holding a `MASTERED` edge and in progress is holding an `IN_PROGRESS` edge, at both depths; the score stays on the rich context as its own fact. Row 7 measured the two readings the builds then held ([§ Row 7, measured](#row-7-measured-2026-12-23-1913)) and changed neither. Built after row 7 (#1914): one definition beside the model, `core/models/pathways/knowledge_standing.py`, read by both builds ([§ One meaning of mastered, measured](#one-meaning-of-mastered-measured-2026-12-24-1914)). His words settle mastered and in progress; a Ku holding both edges is mastered and only mastered, and its score on the rich context is its `MASTERED` edge's: the arc's readings, his to reverse. `recently_mastered_uids` follows with no edit. |
| 2026-12-24 | To six recommendations put to him together, the sixteenth to the twenty-first questions of this arc: "let's go with your recommendations for Q16-Q21". The first of the six, in words: learning counts toward Momentum only when it raises it. The learning factor of the Momentum on the Insights card "Am I living toward my life path?" is averaged in when it is at or above the average of the other factors, and left out otherwise, so mastering knowledge never lowers the number. Built between rows 7 and 8 (#1916): [§ Momentum: mastering knowledge never lowers it, measured](#momentum-mastering-knowledge-never-lowers-it-measured-2026-12-24-1916). |
| 2026-12-24 | By the same answer ("let's go with your recommendations for Q16-Q21"), the sixth of the six recommendations put to him together, in words: a prerequisite is met when the learner has mastered it. Every reader that decides whether a prerequisite is met asks whether the learner holds the `MASTERED` edge to it; the score on an edge says how well and never whether, so a Ku mastered at a low score is met and a Ku studied to a high one is not. Built between rows 7 and 8 (#1917): [§ A prerequisite is met when mastered, measured](#a-prerequisite-is-met-when-mastered-measured-2026-12-24-1917). |
| 2026-12-24 | By the same answer ("let's go with your recommendations for Q16-Q21"), the fourth of the six recommendations put to him together, in words: the workload score counts what is left of today: the tasks due today or overdue (not every open task), today's events, and the daily habits due today and not yet done; over the same capacity (the day's minutes at fifteen an item), capped at 1.0 as before. This replaces what rows 3 and 4a left the score counting. Built between rows 7 and 8 (#1919): [§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919). |
| 2026-12-24 | By the same answer ("let's go with your recommendations for Q16-Q21"), the second of the six recommendations put to him together, in words: a choice can be marked as going against a principle at any time once the choice exists, on the choice's page, beside the control that records a principle informing it, as a second list ("Went against"). One choice cannot honour and go against the same principle: marking one removes the other. Only the user's own principles can be marked. The fact is the edge `(Choice)-[:CONFLICTS_WITH_PRINCIPLE]->(Principle)`. Row 6b (#1920): [§ Row 6b, measured](#row-6b-measured-2026-12-24-1920). |
| 2026-12-24 | By the same answer ("let's go with your recommendations for Q16-Q21"), the fifth of the six recommendations put to him together, in words: a review is a dated note kept on the choice itself, as a list (no new node type), added from an "Add review" box on the choice's page and shown newest first. The Analytics "Reviewed" tile counts the choices with a review dated in the period. Built between rows 7 and 8 (#1921): [§ The choice review log, measured](#the-choice-review-log-measured-2026-12-24-1921). |
| 2026-12-24 | By the same answer ("let's go with your recommendations for Q16-Q21"), the third of the six recommendations put to him together, in words: focus is stored as an edge from the user to the task and to the goal (as the life path's `ULTIMATE_PATH` edge is), one at a time, written by one statement that moves it; one button on the task's page and one on the goal's; the task focus is cleared when the task is completed or cancelled. Where each button sits is his to move afterwards. Row 8 (#1922): [§ Row 8, measured](#row-8-measured-2026-12-25-1922). The edge is `(User)-[:FOCUSES_ON]->(Task)` and `->(Goal)`. Two things the row decided on his behalf, both his to reverse and both stated there: a paused or postponed task also reads as no focus, and the goal takes the task's rule (a goal that is not active reads as no primary goal). |
| 2026-12-24 | To two recommendations put to him together: "let's go with both of your recommendations". The first of the two, in words: a task's knowledge prerequisites are the Kus it requires (`REQUIRES_KNOWLEDGE`). Applying knowledge is how a learner comes to master it, so the Kus a task applies never withhold it from the daily plan. Built between rows 7 and 8 (#1918): [§ A task's prerequisites are what it requires, measured](#a-tasks-prerequisites-are-what-it-requires-measured-2026-12-24-1918). |
| 2026-12-24 | By the same answer ("let's go with both of your recommendations"), the second of the two, in words: ZPD's "prerequisites met" stays as it is, counted from what the learner has engaged with, because its zone is built from lived engagement on purpose. Only its wording changes, to "prerequisites engaged", when ZPD is next changed. Nothing is built for it. |
| 2026-12-24 | To two questions put to him together: "RE the two questions, lets go with your recommendations". The first, in words: no page control for saying what knowledge a task requires, for now. A picker is a design of its own, for when a learner or a curriculum task template needs one. Nothing is built for it; the doors that write it are in [§ A task's prerequisites are what it requires, measured](#a-tasks-prerequisites-are-what-it-requires-measured-2026-12-24-1918). |
| 2026-12-24 | The second, by the same answer, in words: a new read family is a new registry entry; a key on a row a statement already projects may join it while the plan-cache guard passes. The rule protects the size a statement may have, not the number of entries. Reworded where the build is described in row 9 (#1934): [§ Row 9, measured](#row-9-measured-2026-12-28-1934). |
| 2026-12-25 | "RE the security find on main: let's go with your recommendation". In words: the offline cache is emptied at sign-out and when another account signs in; offline reading stays for the signed-in account (#1923): [§ The offline cache follows the account, measured](#the-offline-cache-follows-the-account-measured-2026-12-25-1923). |
| 2026-12-25 | "RE the still open questions: let's go with your recommendations", five rulings. In words: (1) a choice's file gets a key for a principle the choice went against, and (2) the vault shape of a choice's reviews is designed with it, in one small pull request (#1932, [§ measured](#what-a-choice-file-can-say-measured-2026-12-28-1932)). (3) The formulas of the Principles dot and of the alignment card stay as they are after a first honest mark ([§ Row 6b, measured](#row-6b-measured-2026-12-24-1920), "A first mark"). (4) A paused or postponed task and a draft or paused goal are no focus, as built (#1922, [§ Row 8, measured](#row-8-measured-2026-12-25-1922)). (5) The life path's two edges, when two designations meet, are a small pull request of their own in the shape of the focus move (#1931, [§ measured](#one-life-path-under-designations-at-once-measured-2026-12-28-1931)). |
| 2026-12-25 | "RE [the next question]: let's go with your recommendation". In words: nothing of an account's pages is left in the browser after a sign-out (#1924): [§ measured](#nothing-of-an-accounts-pages-is-left-in-the-browser-after-a-sign-out-measured-2026-12-25-1924). |
| 2026-12-25 | To merging #1924 with a known finding, and the fix for that finding first: "yes". The finding is item 13 of its "Found and not fixed"; the fix is #1925: [§ measured](#no-signed-in-page-answers-a-post-with-a-whole-document-measured-2026-12-26-1925). |
| 2026-12-26 | "let's go with your recommendations for both questions". In words: what an account typed and did not send is not put back for the next account, and it is cleared only when a page is shown under another session (#1926, [§ measured](#what-an-account-typed-and-did-not-send-is-not-put-back-for-the-next-account-measured-2026-12-27-1926)); the CSRF token bound to the session is a small pull request of its own after this arc. |
| 2026-12-26 | "proceed wuth your recommendations also" (sic). In words: a visible sign when a form sent by htmx cannot reach the server is a small pull request of its own, after the CSRF one. |
| 2026-12-26 | To the recommendation that the integration tests' app is CORE unless a test asks for FULL: "yes". On 2026-12-28 he put it first in the order, ahead of the fixes still to build and row 9. In words: a run of the tests reaches no paid provider unless its command line asks (#1930, [§ The Test App's Tier](/TESTING.md#the-test-apps-tier)). |
| 2026-12-28 | To the last finding of #1931's review, that an enrolment and the day's snapshot, which now take the learner's lock, can deadlock with a write that creates an edge of the learner without it: "yes". In words: it is a known cost, and the wider fix is filed ([§ One life path under designations at once, measured](#one-life-path-under-designations-at-once-measured-2026-12-28-1931), "What the lock costs" and "Found and not fixed", 1). |
| 2026-12-28 | To two recommendations put to him together: "yes". The first, in words: a line already in the note at its last sync no longer undoes a mark made in the app since, in either direction; a line the learner adds or changes still counts; the old line stays in the note, out of date, until they edit it. A link they only remove in the app is still put back by its line at the note's next edit, as every link written in a note is. He was told both costs. It is built with the key he had ruled on 2026-12-25, by which a choice's file marks a principle the choice went against (#1932): [§ What a choice file can say, measured](#what-a-choice-file-can-say-measured-2026-12-28-1932). |
| 2026-12-28 | The second, by the same "yes", in words: a choice's reviews stay in the app for now, and a file naming `reviews:` stays refused. The design (the note's reviews follow the note, the app's are never touched) is written down and not built: [its case file](../choice-reviews-from-a-file.md). He was told that someone who works only in Obsidian has to open the app to add a review, and that deleting the note still deletes the choice and its reviews. |
| 2026-12-28 | To the end of #1932's review, one last round for how two files share a link, and that part comes out if it fails again: "yes". It failed again and is out ([§ What a choice file can say, measured](#what-a-choice-file-can-say-measured-2026-12-28-1932)). |
| 2026-12-28 | To merging #1933 after two review rounds with a known finding: "yes". How far a vault note may expand when its YAML is read has no limit, on `main` before it too. One limit, where a note is parsed, is a small security pull request of its own after this arc ([§ A value inside a map in a vault note, measured](#a-value-inside-a-map-in-a-vault-note-measured-2026-12-28-1933), "Found and not fixed", 5). |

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

The class holds 148 fields now: 146 of the 161 (94 with a writer and a reader, 2 internal, 47
staged or held, 3 identity) and two the census did not count. The census took two constants,
`context_version` and `cache_ttl_seconds`, for fields with a writer; nothing writes them, and
[§ Row 9, measured](#row-9-measured-2026-12-28-1934) counts them apart. The two added fields are
`completed_event_uids`, which row 6 adds because "attended" is the count of completed events and no
field of the 161 carries them ([§ Row 2, measured](#row-2-measured-2026-12-22-1898), 2); and
`pending_daily_habits`, which #1919 adds because the workload score counts the daily habits
still to do today and no field carried them ([§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919)).
The measured sections below state the count as it stood when each was written (146, then 147).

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
| `current_energy_level` | 6 | 2 | ruled unnecessary; the schedule keeps its guess from the workload score ([§ Row 2, measured](#row-2-measured-2026-12-22-1898), 1) |
| `event_attendance` | 1 | 2 | no attendance quality is stored; "attended" is the count of completed events, which arrives with row 6 ([§ Row 2, measured](#row-2-measured-2026-12-22-1898), 2) |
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
| `task_priorities` | 1 | 5 | each open task's priority as a number from 0 to 1 (rich depth: the standard build leaves it empty) |
| `this_week_task_uids` | 1 | 5 | tasks due from Monday to Sunday of the current week, the user's zone, whatever their status |
| `recurring_event_uids` | 1 | 6 | upcoming events that repeat |
| `missed_event_uids` | 2 | 6 | an event dated before today (the user's zone) and within the last 7 days, not completed and not cancelled |
| `resolved_choice_uids` | 2 | 6 | the user's choices that have been decided |
| `decisions_aligned_with_principles` | 3 | 6 | the count of the user's choices that one of their principles informs |
| `decisions_against_principles` | 2 | 6b | the count of the user's choices, decided or not, marked as going against a principle they own (the `CONFLICTS_WITH_PRINCIPLE` edge from the choice), whatever that principle's status; written at the rich depth |
| `recently_mastered_uids` | 2 | 7 | the Kus of `mastered_knowledge_uids` whose mastery is dated at or after the start of the context's window (rich depth: the standard build has no window and leaves it empty) |
| `completed_path_uids` | 1 | 7 | the learning paths the user is enrolled in whose enrollment is marked completed |
| `current_learning_path_uid` | 8 | 7 | among the paths the user is enrolled in and has not completed: the one holding the step most recently put in progress and still held (a held step in no such path is passed over for the next; a step two such paths hold names the more recently enrolled; ties in uid order); with no held step in any of them, the most recently enrolled; with no such path, none. Owning a path is not enrolling in it |
| `current_task_focus` | 4 | 8 | the task the user marks as their focus, one at a time, read while the task is open (draft, scheduled, active, blocked): a completed, cancelled, paused or postponed task reads as no focus |
| `primary_goal_focus` | 9 | 8 | the goal the user marks as primary, one at a time, read while the goal is active |

### Staged (39)

Each is marked `# STAGED:` where it is declared. The register is
[Staged Context Fields](../staged-context-fields.md); the eleven that wait on the per-domain progress
design are in [Per-Domain Progress Design](../per-domain-progress-design.md).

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
[Assigned Exercises After ADR-091](../assigned-exercises-after-adr-091.md), which holds both designs.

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
| 2 | Three fields with readers are deleted | `current_energy_level` (the schedule keeps its guess; the context APIs drop the key), `event_attendance` ("attended" is the count of completed events), `milestone_tasks` (and the contextual task's `is_milestone` if nothing else sets it). | nothing | done #1898 |
| 3 | Habits by cadence, and keystone habits | `daily_habits`, `weekly_habits`, `keystone_habits` are written at every depth their readers read at. The workload score starts counting daily habits: measured before and after on the live users. | nothing | done #1899 |
| 4 | Blocked and overwhelmed | `is_blocked` and `is_overwhelmed` are derived where the workload score is. After row 3, because row 3 changes the score. What the score counts is row 4a's question; `is_overwhelmed` follows the score, whatever that row makes of it. Since #1905, blocked leaves out a Ku the learner has mastered ([§ Row 4, measured](#row-4-measured-2026-12-22-1900)). | row 3 | done #1900 |
| 4a | The workload score with habits in it | The row measured two candidates for what the workload score counts (a daily habit weighs its own duration; the schedule's committed share leaves habits out) and built neither: the score stays as row 3 left it, and the schedule's free minutes are the horizon less the calendar's events, capped at the day's minutes, with no share taken for the score (`ScheduleIntelligenceMixin._calculate_available_minutes`). A score at its cap still recommends rest; the tasks and habits offered beside it are marked against the time the day has. The summary's "overloaded" alert, tested above 1.5 on a score capped at 1.0, is deleted with the two `ContextAlert` keys it alone set. The alert line Askesis hands the model at a score of 1.0 reads "Workload at daily capacity". [§ Row 4a, measured](#row-4a-measured-2026-12-23-1904). | the design | done #1904 |
| 4b | A habit is offered only when it is due and not done today | The four places a habit is offered for today keep only the habits that recur on the user's day and are not done on it, by the calendar's own rule for a habit's occurrences on a day (`CalendarService.habit_items_for_day`: the habits that recur on the day, each carrying the day's completion state): the daily plan's first slot (every active habit, ranked; not an at-risk read) and its daily-habits slot, and the schedule's at-risk item and its streak item. | nothing | done #1901 |
| 5 | Goals and tasks | `goal_deadlines` and `at_risk_goals` are written at both depths, `this_week_task_uids` at both, `task_priorities` at the rich depth. One rule says whether a goal is behind its pace and whether it is at risk (`core/models/goal/pace.py`); its readers are the populator, `Goal.is_on_track()` and `Goal.expected_progress_percentage()`, the "Behind schedule" line of `_PredictiveMixin._identify_risk_factors` (the list `assess_goal_risk` and `predict_goal_success` answer with), the "Slow progress rate" line of `GoalsProgressService.identify_risk_factors` (the completion forecast's list), and `predict_future_state` through the field. The "right now" card offers, of the tasks due today, the open ones, highest priority first, then three. `this_week_task_uids` has its only reader in the profile-hub stats, which no route reaches ([§ Row 0, measured](#row-0-measured-2026-12-22-1896), 5): it is written as ruled, not staged (ruled 2026-12-22). [§ Row 5, measured](#row-5-measured-2026-12-23-1906). | nothing | done #1906 |
| 6 | Events, choices and aligned decisions | `recurring_event_uids`, `missed_event_uids`, `resolved_choice_uids` and `decisions_aligned_with_principles` are written. Recorded for this row when row 2 was built (a decision of the arc's, not a ruling of Mike's): the completed events. A new field, `completed_event_uids`, holds the user's events whose status is completed, is written at every depth its readers read at, and the profile-hub stats' `attended` becomes its count ([§ Row 2, measured](#row-2-measured-2026-12-22-1898), 2). One read already looks for the name: `get_blocked_for_user` on the relationship service (staged, no caller) passes over a completed entity by its own status, then by its uid in the context's `completed_<domain>_uids`, read by a computed name that for Events is `completed_event_uids`. [§ Row 6, measured](#row-6-measured-2026-12-23-1908). | nothing | done #1908 |
| 6b | A choice that dishonours a principle | The fact is `(Choice)-[:CONFLICTS_WITH_PRINCIPLE]->(Principle)`, declared in the registry at both ends beside the principle ↔ principle meaning of the same type. The owner marks it on the choice's page, in a "Principles" section with two lists ("Informed by", "Went against"), one form and a Remove button per row (`POST /api/choices/{uid}/principles` and `/principles/unlink`), at any time once the choice exists and only against a principle they own. One choice and one principle hold one of the two links at most: the statement that writes either deletes the other, at every writer (the page's door, the two JSON link doors, a choice file, a principle file, an Edge file), each taking its nodes' locks in ascending uid order first. The rich build writes `decisions_against_principles` as the count of the user's choices carrying the edge to a principle they own. The principle's page lists the choices that went against it, read-only. Residuals 12 and 17 are struck ([§ Row 6b, measured](#row-6b-measured-2026-12-24-1920)). | the design (ruled 2026-12-24) | done #1920 |
| 7 | Learning | `recently_mastered_uids`, `completed_path_uids`, `current_learning_path_uid`. `completed_path_uids` has its only reader in the profile-hub stats, which no route reaches ([§ Row 0, measured](#row-0-measured-2026-12-22-1896), 5): it is written as ruled, not staged (ruled 2026-12-22). `completed_path_uids` and `current_learning_path_uid` are written at both depths from one row per enrollment and the held steps, by one rule (`core/models/pathways/enrollment.py`); `recently_mastered_uids` at the rich depth, from the mastered set and the dates the context already holds ([§ Row 7, measured](#row-7-measured-2026-12-23-1913)). Since #1914 the mastered set and the in-progress set are the edge at both depths ([§ One meaning of mastered, measured](#one-meaning-of-mastered-measured-2026-12-24-1914)). | nothing | done #1913 |
| 8 | Focus | `current_task_focus` and `primary_goal_focus`. The choice is an edge, `(User)-[:FOCUSES_ON {set_at}]->(Task)` and `->(Goal)`, at most one to each kind, in no registry config. One statement moves it under the user's lock (`UserBackend.move_focus`: the older edge of the kind deleted, the new one merged) and one clears it for this thing only; no other writer can be handed the type. The read decides what the focus is: both builds read the edges as one key on the user's row of a statement they already run, and the populator takes the task focus among the open tasks and the primary goal among the active goals, so a finished or paused thing reads as none and no finishing statement changes. One button on the task's page and one on the goal's (`POST /api/{tasks,goals}/{uid}/focus` and `/focus/clear`, owned by `UserService`, which drops the cached context at once). The daily plan's rationale says "aligned with primary goal" only when a planned task contributes to it. The pages were screenshotted at 375px for Mike; where each button sits is his to move. | the design (ruled 2026-12-24) | done #1922 |
| 9 | The record | `UNIFIED_USER_ARCHITECTURE.md`, `USER_CONTEXT_INTELLIGENCE.md`, the skill and CLAUDE.md say what the class now is; the class's two docstrings stop pointing at this ledger; this ledger moves to `done/`. The arc's promise is measured first, over all 148 fields. [§ Row 9, measured](#row-9-measured-2026-12-28-1934). | rows 0 to 8, 4a, 4b, 6b | done #1934 |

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
  [Staged Context Fields](../staged-context-fields.md), 11 name
  [Per-Domain Progress Design](../per-domain-progress-design.md), 8 name
  [Assigned Exercises After ADR-091](../assigned-exercises-after-adr-091.md) and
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
   ([Tasks+ / One-Chrome Follow-ons](../tasks-plus-follow-ons.md), the doorless-surfaces census).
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

## Row 2, measured (2026-12-22, #1898)

`main` was at `05f8d8b22`.

- **The type probe, repeated for the three at once:** nine typed accesses in five files: eight
  reads (`current_energy_level` six, `event_attendance` one, `milestone_tasks` one) and one keyword
  argument, in an integration test that built a context with an energy level and asserted nothing
  on it. No write: none of the three had a writer. A control, `task_priorities` stripped beside
  the three, showed its four readers. A scan of the tracked Python for the three names as string
  constants, keyword arguments and computed-name `getattr` found the same sites and no other;
  `milestone_tasks` in the goal task generator is that service's own flag, method and local
  variable.
- **The class holds 146 fields.** The 20 `# STAGED:` marks cover the same 47.
- **What each reader answered, and answers:**

  | Reader | Door | Before, for every user | After |
  |---|---|---|---|
  | the schedule's energy guess | `GET /insights/hub/{question}`, the schedule card | the guess: the field's branch was never taken | the same guess |
  | the dashboard's `capacity` map | `GET /api/context/dashboard` | `energy_level: ""` | no `energy_level` key |
  | the summary's `key_metrics` map | `GET /api/context/analysis`, and `GET /api/context/health` as `metrics` | `energy_level: "unknown"` | no `energy_level` key |
  | the profile-hub stats' `attended` | none | 0 | 0, a constant (2 below) |
  | a contextual task's `is_milestone` | none: no route returns a contextual task | `False`, and `to_dict` emitted the key | the field and the key are gone |

  Nothing read the key in any of the three responses: no page, no script, no test.
  `DashboardCapacityInfo` and `KeyMetrics` lose `energy_level` with it.
- **The tests:** each of the three maps is held to its exact keys, and so is what a contextual
  task adds to the base map. All four failed on `05f8d8b22`, each on the one extra key. The energy
  guess is pinned at its boundary (0.7 is "medium", 0.71 is "low"); the pin passed before the
  change, since nothing changes for a real context, and was made to fail once by moving the
  threshold to 0.8.
- **No reader sees a difference but the three responses:** each of the three live users' rich
  contexts was built read-only before the change and after it. Every surviving field but
  `last_refresh`, 145 of them, is equal by exact value. Each user's energy guess ("medium"),
  schedule recommendations and profile-hub event stats are the same before and after.

Where the census differs from this ledger as it was written:

1. The Deleted table said the schedule keeps its guess "from the time of day and the workload".
   The guess reads the workload score alone: "low" above 0.7, otherwise "medium". The time of day
   enters the schedule elsewhere, in what a learning candidate requires and in how well a candidate
   fits the slot. The cell now says what the guess reads, and so does the method's own comment,
   which had the same words.
2. "Attended is the count of completed events" could not be built in this row: no context field
   carries completed events, at either depth. The standard build, which the profile-hub stats
   read, matches only events dated today or later and returns two uid lists with no status. The
   rich build holds the window's events as models, so it can count the completed ones inside the
   window and none before it. Tasks and goals have `completed_task_uids` and `completed_goal_uids`
   at both depths; events have no counterpart. The live count of completed events is 0, 0 and 0
   (one user owns five events, all scheduled). So this row deletes `event_attendance` and leaves
   `attended` a constant 0, as the choice and journal stats beside it are, and the count is
   recorded for row 6, which already has to read events dated before today for
   `missed_event_uids`. That is a decision made while the row was built, on Mike's behalf, not a
   ruling of his. It adds a field the census did not count, so the class ends the arc at 147.
3. The row named the context APIs that drop the energy key as two. There are three doors: the
   health view's `metrics` is the summary's `key_metrics` map.
4. Three things went with the fields: `ContextualTask.is_milestone` and its `to_dict` key (one
   setter and no reader; the one caller of that `to_dict` has no caller), the two TypedDict keys,
   and the `EnergyLevel` import in the class file. The enum stays: `User.preferences.energy_pattern`
   uses it.
5. One docstring said the daily plan considers the user's energy level and workload score, and
   another that it plans under energy constraints. It reads neither: the daily plan's own
   docstring names both as the schedule's inputs. The two docstrings now leave them out.

**Lesson:** a ruling that says what a number is names a meaning, not a carrier. Before a deleted
field's reader is pointed at "the count of X", find the field that holds X at the depth that
reader reads at. Where there is none, the count is a writer's work, and it belongs to the row
that already reads those nodes.

## Row 3, measured (2026-12-22, #1899)

`main` was at `1dea19c27`.

- **The type probe, repeated for the three at once:** 17 typed accesses in nine files: the 13
  production reads the census counted (`keystone_habits` nine, `daily_habits` three,
  `weekly_habits` one), two reads in the class's own methods (the workload formula and the item
  count in the capacity warning), and two keyword arguments in an integration test that builds a
  context by hand to prove the workload formula. No write. A control, `active_habit_uids`
  stripped beside the three, showed 54 accesses of its own. A scan of the tracked Python for the
  three names as string constants, keyword arguments and computed-name `getattr` found the same
  sites and no other.
- **The class holds 146 fields.** The `# STAGED:` marks cover the same 47.
- **Where each is written:** `UserContextPopulator.populate_habit_kinds` fills the three from the
  row both builds already read for each active habit (`HabitAdherenceRow`). The standard build
  calls it in `populate_from_consolidated_data`, the rich build in `populate_standard_fields`,
  each before the builder derives the workload score. The row carried the recurrence already and
  gained one key, `is_identity_habit`, in the one fragment both statements compose. No statement
  and no section was added.

  | Statement | Depth | Before | After |
  |---|---|---|---|
  | `CONSOLIDATED_QUERY` | standard | 8,841 characters, 175 lines | 8,885 characters, 175 lines |
  | the registry's `habit_adherence` | rich | 867 characters, 11 lines | 911 characters, 11 lines |

  The largest registry statement is `tasks_and_goals` as before (11,783 characters, 144 lines).
  The plan-cache guard passed on the old source and on the new (15 of 15).
- **"Active" is the same at both depths:** the user owns the habit and its status is `active`. At
  the standard depth the uid list and the rows come from one match. At the rich depth they come
  from two statements run together, and the lists follow the uid list: a row for a habit that
  list does not hold joins nothing.
- **Order:** each list is `active_habit_uids` with the other habits taken out, in its order. No
  statement orders its habits, so that order is whatever the match returned for the build.
- **Each reader of the three, its depth and its door:**

  | Reader | Depth | Door | Before, for every user | After |
  |---|---|---|---|---|
  | the dashboard's three habit counts | rich | `GET /api/context/dashboard`; `GET /api/context/prediction/future-state` copies the map | 0, 0, 0 | the counts |
  | the daily plan's daily-habits slot | rich | `GET /api/context/next-action` | adds nothing | up to three daily habits the first slot left out, 15 minutes each, while they fit the day |
  | the schedule's habit items | rich | `GET /insights/hub/right-now` | none offered for its streak | one for each of the first three daily habits that is not at risk |
  | the workload formula | both | each reader of the score, below | active tasks and today's events | and daily habits |
  | the capacity warning's item count | rich (the cached context) | the `/search` banner | leaves habits out | counts daily habits |
  | a prioritised habit's `is_keystone` | rich, by the daily plan's first slot | none: no route returns the flag | False | True for an identity habit; no score reads it there |
  | a log line in `get_habit_priorities_for_user` | rich | the log | `keystone=0` | the count |
  | `get_actionable_habits_for_user` | its caller's | none: no caller | no keystone bonus | an identity habit is raised |
  | `schedule_events_for_all_habits` (two reads) and the routine's habit selection | their caller's | none: staged (`PLANNED_METHODS`) | list order | keystone habits first |
  | `get_keystone_habits`, `identify_potential_keystone_habits` | their caller's | none: no caller | `[]`; every active habit examined | the identity habits; an identity habit is skipped |

  No reader takes one of the three off a standard context at a live door. The standard build
  writes them all the same, and derives its score from `daily_habits`.
- **Each reader of the workload score.** It is written in one place, the builder's
  `_finalize_context`, which both builds call, from `calculate_current_workload`.

  | Reader | Depth | Door | What it does with the score |
  |---|---|---|---|
  | the schedule: a rest recommendation, the free minutes, the energy guess | rich | `GET /insights/hub/right-now` | rest at 0.9 or more; free minutes less the score's share (row 4a took the share out: [§ Row 4a, measured](#row-4a-measured-2026-12-23-1904)); "low" above 0.7 |
  | the life-path momentum factor | rich | `GET /insights/hub/alignment`, for a user with a life path | `(1 - score) * 0.5 + 0.25` |
  | the capacity warning | rich (the cached context) | the `/search` banner | a warning at 0.8 or more, "at capacity" at 1.0 |
  | the dashboard's `capacity.current_workload` | rich | `GET /api/context/dashboard` | the number |
  | the summary's `insights.capacity_utilization` | rich | `GET /api/context/analysis` | the number |
  | the summary's "overloaded" alert (deleted by row 4a) | rich | `GET /api/context/analysis`, `GET /api/context/health` | fired above 1.5, which a score capped at 1.0 never reaches |
  | Askesis, the context block's two workload lines and the "add challenge" suggested action (`ResponseGenerator.build_llm_context`, `generate_actions`) | rich | the Askesis ask routes (`/api/askesis/ask`, `POST /askesis/api/submit`), FULL tier | "Current Workload: N%" and "Capacity Available: N%"; the action below 0.5 |
  | Askesis, every other read: the "Increase challenge level" recommendation, the state score, the sustainability and overload figures, the state summary's workload, the "High workload detected" insight | its caller's | none: the four facade methods that reach them (`AskesisService.analyze_user_state`, `get_next_best_action`, `identify_patterns`, `calculate_system_health`) have no caller | a recommendation below 0.5; +0.1 below 0.7; 1 minus the score, and the score; the number; an insight above 0.8 |
  | `assess_goal_feasibility` | its caller's | none: staged (`PLANNED_METHODS`) | infeasible above 0.8 |
  | the profile-hub stats' `activity_score` | standard | none: no route | the score times 100 |

- **The three live users, read-only, before the change and after it.** One user owns four
  habits: all active, all daily, none marked as an identity habit. The other two own none.

  | For the user with habits | Before | After |
  |---|---|---|
  | `daily_habits`, both depths | `[]` | the four, in `active_habit_uids` order |
  | `weekly_habits`, `keystone_habits`, both depths | `[]` | `[]` |
  | the workload score, both depths | 0.05: one task, no event today, over 300 // 15 | 0.25: and four daily habits |
  | the dashboard | `daily_count` 0, `current_workload` 0.05 | 4, 0.25 |
  | the summary | `capacity_utilization` 0.05 | 0.25 |
  | the daily plan | three habits, 190 minutes, utilization 0.6333333333333333 | a fourth habit (the daily one the first slot left out), 205 minutes, 0.6833333333333333 |
  | the schedule card | one task and three at-risk habits | the same: all four habits are at risk, so none is offered for its streak |
  | the search banner | the overdue-tasks warning alone | the same: 0.25 is under 0.8 |
  | the Askesis prompt | "Current Workload: 5%", "Capacity Available: 95%" | "Current Workload: 25%", "Capacity Available: 75%" |
  | the alignment card | "undefined": no life path | the same |
  | the profile-hub stats (no route) | `activity_score` 5.0 | 25.0 |

  For this user every other field but `last_refresh`, 143 at each depth, is equal by exact
  value. The plan's first-slot habits (the top three of every active habit, ranked: the slot is
  not an at-risk read, [§ Row 4b, measured](#row-4b-measured-2026-12-22-1901)), its priorities,
  tasks, learning and warnings, and the health view, are the same. No threshold a reader applies to the score (0.5, 0.7, 0.8, 0.9,
  1.0) is crossed. For each of the other two users every field but `last_refresh`, 145 at each
  depth, is equal by exact value, and each door answers what it answered.
- **The tests:** a learner with one habit of each recurrence, two identity habits, a paused one,
  one with no recurrence stored and another user's, created at the real door: the three lists at
  each depth through the builder, each in `active_habit_uids` order; the score and the capacity
  warning's count at each depth; the dashboard's counts; a prioritised habit's keystone mark; the
  plan's fourth slot; the schedule's streak items. Eleven of the twelve failed on `1dea19c27`
  (the twelfth checks the seed). The populator's
  rule over every `RecurrencePattern` member and none, and the mark true, false and absent,
  through both populate methods: 18 failed. The exact pin of the row both statements project,
  with the two builds' lists and score beside it: three failed. Each control failed once on
  purpose: the source (weekends out of the daily set, every-two-weeks out of the weekly set,
  monthly into it, either build not sorting, the mark read by truthiness, the lists in row order,
  keystone requiring a cadence, the fragment without the mark, the keystone list left empty) and
  the instrument (the identity habit seeded without the mark,
  the paused habit left active).

Where the census differs from this ledger as it was written:

1. The census counted the read sites of the three fields. It did not list the readers of the
   workload score, where a user sees this row. They are in the second table above: Askesis reads
   it in four files, and two readers have no door.
2. Of the nine `keystone_habits` reads, six sit in methods with no production caller: one in
   `get_actionable_habits_for_user`, three in the staged habit scheduler, two in the progress
   service. One is a log line. One sets a flag on the daily plan's first slot that no route
   returns. The dashboard's `keystone_count` is the one door that shows the field. (The habits
   list's keystone filter reads the mark off the habit, not this field.)
3. A habit with no recurrence stored is in neither cadence list, as ruled, so the workload does
   not count it. The adherence rate and the at-risk rule treat the same habit as due every day
   (`core/models/habit/adherence.py`). The create door defaults a habit to daily; a vault file
   without the field stores none. No live habit is in that state.
4. A weekdays habit and a weekends habit are in `daily_habits` on every day of the week, as
   ruled, so the workload counts a weekdays habit on a Sunday. (Since #1919 the workload
   counts a daily habit only on a day it recurs and is not yet done: [§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919).)
5. "`keystone_habits` has no writer" was a registered residual of the
   [habit completion bundle](../habit-completion-persistence-bundle.md). It is closed there.
6. **Measured, and ruled since (2026-12-22).** The default day is 60 minutes, which the
   formula reads as four items. With this row a daily habit is an item as a task is, so four
   daily habits alone, with no task and no event, bring the score to 1.0. Measured on a seeded
   learner in that state, against the same learner with the habits left out of the score: the
   score 0.0 to 1.0; the schedule's free minutes in its eight-hour horizon 60 to 0; its energy
   guess "medium" to "low"; the schedule card leads with the rest recommendation and offers
   three habits for their streaks, each marked as not fitting the time the user has; the search
   banner says "You're at your daily capacity (4 active items)"; the Askesis prompt says
   "Current Workload: 100%". Four active tasks gave the same score, banner and prompt before
   this row. No live user is in that state: the one with habits has a 300-minute day. The
   schedule's free minutes take the score's share of the horizon, so a daily habit now takes
   time from the same horizon the schedule offers it in; the method's docstring says so (row 4a
   took the share out). What
   the score should count was raised to Mike, who ruled that this row stands and that the
   question is row 4a's. Row 4 derives `is_overwhelmed` from a score of 1.0 or more and follows
   the score. What the score counts was ruled again on 2026-12-24: what is left of today
   ([§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919)).

**Lesson:** a field written for the first time is the first run of every branch its default kept
closed. Before this row the only tests that set any of the three built a context by hand for the
workload formula; the plan's daily-habits slot, the schedule's streak item and the keystone mark
had never run, in a test or for a user. Read each reader's branch behind the default before
writing the field, and test the branch through the real build, not only the list.

## Row 4, measured (2026-12-22, #1900)

`main` was at `4ed8446be`.

- **The type probe, repeated for the two at once:** 16 typed accesses in eight files: the nine
  production reads the census counted (`is_blocked` six, `is_overwhelmed` three) and seven in
  tests: four in an integration test that built a context with `is_overwhelmed` set by hand and
  read it back, and one keyword argument in each of three Askesis unit-test helpers. No write. A
  control, `current_workload_score` stripped beside the two, showed 37 accesses of its own. A
  scan of the tracked Python for the two names as string constants, keyword arguments and
  computed-name `getattr` found the same sites, the two keys of the state summary's `capacity`
  map (nothing reads the keys) and one keyword site that arrives through `**overrides`. Every
  other `is_blocked` in the tree is another class's.
- **The class holds 146 fields.** The `# STAGED:` marks cover the same 47.
- **Where each is written:** the builder's `_finalize_context`, which both builds call last,
  on the two lines after the score. No statement, key or populator line was added.

  | Flag | What it is | Standard depth | Rich depth |
  |---|---|---|---|
  | `is_overwhelmed` | the workload score is 1.0 or more: the score is capped at 1.0, so equal to it | from the score the standard build derives | from the score the rich build derives |
  | `is_blocked` | `blocked_knowledge_uids` is not empty | `False` for every user | true when a Ku the user has mastered or has in progress has a prerequisite that is not in `mastered_knowledge_uids` (since #1905, a Ku in the prerequisite map that the user has not mastered: a mastered Ku is left out) |

- **`is_blocked` is the rich depth's.** `blocked_knowledge_uids` reads `ku_prerequisites`, which
  the rich build alone writes (the knowledge statement of the registry). On a standard context
  the map is empty, the property answers an empty set and the flag is `False`, whatever the graph
  holds. The comment on the field says so. No reader reads the flag at the standard depth (the
  table below), so the rule that a writer runs at every depth its readers read at holds with no
  read added to the standard statement.
- **Nothing changes an input after the flags are written.** In the standard build the call is the
  last statement before the return. In the rich build only the ZPD capstone follows, and it
  assigns `zpd_assessment` alone. Outside the populator and the builder, the one assignment to a
  context's field anywhere in `core/`, `adapters/` or `ui/` is the cache stamping `last_refresh`.
  A flag set by hand on a context is overwritten by the build.
- **Each reader of the two, its depth and its door.** Every reader takes the base `UserContext`,
  so its depth is its caller's.

  | Reader | Reads | Depth, and the call that shows it | Door | Before, for every user | After |
  |---|---|---|---|---|---|
  | the context block Askesis hands the model (`ResponseGenerator.build_llm_context`) | both flags, four reads | rich: its one caller, the answer pipeline in `core/services/askesis/query_processor.py`, passes it the context `get_rich_unified_context` returned | the Askesis ask routes (`/api/askesis/ask`, `POST /askesis/api/submit`), FULL tier only, on the branch that answers with no guided prompt: the learner set a topic scope, or no step in progress could be opened | no Alerts block | `--- Alerts ---`, then "Blocked by prerequisites" and "Workload overwhelming" (since row 4a, "Workload at daily capacity"), one line for each flag that is true |
  | the next best action (`ActionRecommendationEngine.get_next_best_action`) | `is_blocked` | its caller's | none: `AskesisService.get_next_best_action` has no caller | falls through to a goal action or "Build learning foundation" | "Unblock your progress": study the prerequisite that blocks the most Kus, ahead of any goal action |
  | the state score (`score_current_state`) | `is_blocked` | its caller's | none: its one caller is the next best action, which does not use the result | 0.1 added for every user | 0.1 added only when the learner is not blocked |
  | the state summary's `capacity` map (`UserStateAnalyzer`) | both flags | its caller's | none: `AskesisService.analyze_user_state` has no caller | `False`, `False` | the two flags |
  | the "Progress blocked" insight (`UserStateAnalyzer`) | `is_blocked` | its caller's | none (the same method) | never raised | a risk insight of high impact naming up to five unmet prerequisites |

  Four of the nine reads reach a door, all in the first row: what they change is the text of
  the model's context, at the FULL tier, which no learner reads directly. The other five sit
  behind two facade methods that nothing calls.
- **The three live users, read-only, before the change and after it.** The whole graph holds two
  `REQUIRES_KNOWLEDGE` edges, and no user has a mastered or in-progress Ku.

  | User | Items over the day's capacity | Score, both depths | `blocked_knowledge_uids` | `is_overwhelmed` | `is_blocked` |
  |---|---|---|---|---|---|
  | the user with habits | 5 over 300 // 15 | 0.25 | none | False | False |
  | the second | 0 over 60 // 15 | 0.0 | none | False | False |
  | the third | 0 over 60 // 15 | 0.0 | none | False | False |

  Both flags hold `False` for all three at both depths, as before. For each user every field
  but `last_refresh`, 145 at each depth, is equal by exact value, and each reader above answers
  what it answered: no Alerts block, the same next best action, the same state score and
  summary. No page shows a new number.
- **The tests:** five learners on the default 60-minute day, their tasks created at the real
  door: three open tasks (0.75), four (exactly 1.0), a Ku in progress whose one prerequisite is
  untouched, the same Ku with the prerequisite mastered, and four tasks with the blocked Ku.
  Through the builder at each depth: the score and `is_overwhelmed`; `is_blocked` on the rich
  context, and `False` on the standard one for the blocked learners too; then each reader: the
  alert lines, the next best action's target, the state score, the summary's map and the
  insight. Sixteen of the 55 failed on `4ed8446be`, every case in which a flag is true. The rule
  at its edges through the builder's last step, over a context of each class (three, four and
  five items; a 10-minute and a 0-minute day; a prerequisite unmet, met and absent; a blocked
  task, which is another fact; a flag set by hand), and the alert lines followed through the
  answer pipeline to a model that is never called for real: 23 of 42 failed. Each control failed
  once on purpose: the source (the cap read as more than 1.0, the cap at 0.75, either flag left
  unassigned, the flag assigned before the score, blocked read from the blocked tasks, blocked
  read from any prerequisite met or not, the standard build skipping the last step) and the
  instrument (the blocked learner's prerequisite seeded as mastered, the learner at the cap
  seeded with three tasks, the standard reader handed the rich build). The integration test
  that built a context with `is_overwhelmed` by hand and read it back is deleted: it proved
  that a dataclass stores a keyword.

Where the census differs from this ledger as it was written:

1. The Given-a-writer table counts nine read sites for the two. Four reach a door and five do
   not (the table above). The existing unit tests ran every one of these branches already, on
   contexts built with a flag set by hand; none ran one through the build.
2. **Measured, and an open question, not a ruling.** `blocked_knowledge_uids` counts a Ku the
   user has already mastered. The knowledge statement fills `ku_prerequisites` for a mastered Ku
   as for one in progress, and the property leaves out neither. Measured in memory on a
   hand-built context: a learner who has mastered a Ku and never mastered its prerequisite is
   blocked, the model's context says "Blocked by prerequisites", and the next best action is to
   study that prerequisite. `ready_to_learn_uids`, built beside it, does leave mastered Kus out.
   The readers of the property before this row had the same reach (the entity extraction's
   scope, the "focus on key prerequisites" optimisation, the retriever). No live user has a
   mastered or in-progress Ku, so none is in that state. The flag is built as ruled and follows
   the property; whether "blocked" should leave out what is already mastered is raised to Mike.
   The tests pin the in-progress case and leave the mastered one unpinned. Ruled 2026-12-22 and
   built in #1905: it does, and the mastered case is pinned ("Blocked leaves out mastered
   knowledge", below).
3. Two of the opened branches say more than the flag knows. Neither has a door, and neither is
   changed here. The next best action's rationale is "Completing this prerequisite will unlock
   multiple paths" and its outcome "Unlock blocked tasks and knowledge", for a learner with one
   blocked Ku and no blocked task; among prerequisites that block the same number of Kus the
   one it names follows set order. The "Progress blocked" insight reports the learner's blocked
   tasks (`blocked_task_uids`) as what is blocked: a learner blocked on knowledge alone gets an
   empty list and a count of 0 under that title.
4. "Workload overwhelming" is said at a score of exactly 1.0: four items on the default
   60-minute day, one item on a day shorter than 15 minutes. The same context already says
   "Current Workload: 100%" and "Capacity Available: 0%", and the search banner calls the same
   score "at your daily capacity". The wording is row 4a's, with the score, and row 4a made
   the line "Workload at daily capacity".
5. The two depths do not hold the same knowledge sets. The standard statement matches the
   `MASTERED` edges alone, so a Ku the user has in progress is in `in_progress_knowledge_uids`
   only on a rich context. That is why the flag cannot be derived at the standard depth from
   what that build reads, and it is filed, not changed.

**Lesson:** a derived flag inherits every edge of the property it reads. The ruling named the
property, and the property's name says less than its reach: it counts mastered Kus (it did
until #1905), and at the standard depth it answers empty instead of refusing. Before a flag is written from a property,
read what the property holds in the states its name does not suggest, and say each in the
record.

**Blocked leaves out mastered knowledge (between rows 4a and 5, 2026-12-23, #1905).** `main`
was at `7f3ff172d`. Ruled 2026-12-22 ([§ The rulings](#the-rulings)).

- **Where the rule sits:** in `UserContext.unmet_prerequisites_by_ku`, which passes over a Ku in
  `mastered_knowledge_uids`. `blocked_knowledge_uids` is that map's keys and `is_blocked` says
  whether it holds any, so neither was edited. No field, statement or populator line was added:
  the class holds 146 fields, the `# STAGED:` marks cover the same 47, `ku_prerequisites` is
  filled as before, `ready_to_learn_uids` is unchanged, and `is_blocked` is still `False` on
  every standard context.
- **Why the method and not the property.** The map has seven read sites besides the property,
  and each one's own words are about blocked knowledge: the hub's unblocking order ("each
  unmastered prerequisite scores the number of blocked Kus it holds back") and its count of
  what a recommended step unlocks, the key blocker, the "focus on key prerequisites" list, the
  knowledge predicted ready, the two counts retrieved for a prerequisite question
  (`blocked_knowledge`, `unmet_prerequisites`) and the prerequisites the "Progress blocked"
  insight names. With the rule in the property alone, a learner who is not blocked would still
  be shown a prerequisite that "unlocks 1 unit". `unmet_prerequisites(ku_uid)` is not changed:
  its two readers (the goal task generator, which passes over a mastered Ku itself, and the
  vector-ranked step's `prerequisites_met`) ask about a Ku they chose, and it answers for a
  mastered one as before.
- **Each reader, for a learner who has mastered a Ku and never its prerequisite**, measured in
  memory on hand-built contexts finished by the builder's last step. A learner with a second,
  unmastered Ku that is blocked keeps every answer below for that Ku alone.

  | Reader | Door | Before | After |
  |---|---|---|---|
  | `blocked_knowledge_uids`, `is_blocked` | the readers below | the mastered Ku; `True` | empty; `False` |
  | the context block Askesis hands the model | the Askesis ask routes, FULL tier | "Blocked by prerequisites" | no Alerts block |
  | the hub's unblocking order (method 4) | the Insights card `unblock-first` | the prerequisite, "unlocks 1 unit" | "No prerequisite is holding anything you're learning back right now." |
  | what a recommended step unlocks (method 1) | the Insights card `learn-next` | when the prerequisite is the Ku the learner is on: "unlocks 1", "Unlocks 1 blocked items", and 0.05 on the context source's score (0.55) | no badge, "Ready to learn", 0.5 |
  | the counts retrieved for a prerequisite question | the Askesis ask routes, FULL tier: the model's context and the answer's `context_used` | `blocked_knowledge: 1`, `unmet_prerequisites: 1` | neither key |
  | the next best action, the key blocker | none | "Unblock your progress": study the prerequisite | a goal action or "Build learning foundation"; no key blocker |
  | the state score | none | no tenth for "not blocked" | the tenth |
  | the state summary and the "Progress blocked" insight | none | `is_blocked: True`; the insight, naming the prerequisite | `False`; no insight |
  | "focus on key prerequisites" (more than five blocked) | none | counts the mastered Ku: five blocked and one mastered raise it, as "Unlock 6 knowledge areas" | five is not more than five: not raised |
  | the knowledge predicted ready | none | the mastered Ku, as one prerequisite from ready | not listed |
  | the learning context and its gap analysis | none | the Ku listed twice, at 1.0 and at 0.0, and counted as a gap | listed once, at 1.0; no gap |
  | the entity extraction's scope (`known_or_engaged_ku_uids`) | the Askesis ask routes, FULL tier | holds the Ku, as mastered and as blocked | holds it, as mastered |

  Unchanged, by exact value, in each probed state that holds no such Ku: a Ku in progress with
  an unmastered prerequisite (blocked), one whose prerequisite is mastered (not), a Ku the map
  holds that is in neither knowledge set (blocked: it is not mastered), a Ku that is its own
  prerequisite (blocked until it is mastered), and an empty prerequisite set.
- **The three live users, read-only, before the change and after it.** The graph holds the same
  two `REQUIRES_KNOWLEDGE` edges, both between PathSteps. The users' knowledge edges are two
  `IN_PROGRESS` edges from one user to PathSteps: no user has a mastered or in-progress Ku, and
  no `MASTERED` edge exists. For each user, at each depth, every field but `last_refresh` (145)
  is equal by exact value and every reader above answers what it answered (17 answers at the
  standard depth, 20 at the rich one, the composed hub's three among them): an empty blocked set,
  `is_blocked` `False`, no Alerts block, an empty unblocking order.
- **The tests:** twelve hand-built states and the readers above (176 unit tests, 57 of them
  failing on `7f3ff172d`), five more cases of the rule through the builder's last step
  and three more alert cases through the answer pipeline (8 failing). On the integration graph
  two learners join the five: one who mastered a Ku whose prerequisite is untouched, one who
  did and is also in progress on the blocked Ku. Through the real build: the prerequisite map
  holds the mastered Ku with its prerequisite, the blocked set and the flag leave it out, and
  each reader follows, with the unblocking order through the composed hub and through
  `GET /insights/hub/unblock-first` (12 of 88 failing on `7f3ff172d`). Each control failed once
  on purpose: the source (no exclusion; the exclusion in the property alone; the one-Ku method
  excluding too; blocked only when in progress; a Ku in both knowledge sets read as in
  progress) and the instrument (a state's mastered Ku not mastered, an expected map naming the
  mastered Ku, the integration learner's mastery edge not written, written as in progress, the
  mastered Ku requiring nothing).

Where the census differs from the question as it was raised:

1. The question named the property's readers. The map behind it has seven more read sites,
   two of them behind Insights cards a learner opens at either tier.
2. Measured on the hand-built contexts and not changed here: the learning context lists a
   blocked Ku in progress twice (at 0.5 and at 0.0), and a Ku the map holds that is in neither
   knowledge set counts as blocked. "Progress blocked" still reports blocked tasks under a
   title about knowledge (3, above).

**Lesson:** a rule about a set belongs where the set is made. Seven readers took the map and
one took its keys; the question was asked of the keys. Before narrowing what a derived set
holds, list the readers of what it is derived from, and read each one's own words for whether
it means the same thing.

## Row 4b, measured (2026-12-22, #1901)

`main` was at `5274e6882`.

- **The class holds 146 fields.** The `# STAGED:` marks cover the same 47. No field, statement,
  key or populator line was added: the rule is not the context's.
- **Whose rule it is.** Which habits recur on a day, and which of them are done on it, are
  `CalendarService`'s to say (`core/services/calendar_service.py`: the occurrence generator
  behind `habit_items_for_day`, and the day stamp it puts on each item). The hub restates
  neither. Each of the two methods asks `habit_items_for_day(user_uid, day)` once per call, with
  the day in the user's zone, and reads the stamps through one function, `pending_habit_uids`,
  beside `CalendarItem` in `core/models/event/calendar_models.py`.
- **The calendar reads every alive habit.** Its read of a user's alive habits was a page of a
  hundred, newest first, so a habit older than a hundred others had no occurrence on any day:
  absent from the calendar's pages, and, once absence means "not due today", offered by
  neither method while the context still listed it. The read asks for the whole set
  (`QueryLimit.MAXIMUM`, a full read logged), as the calendar's read of every status already
  did. The review of this row found it.
- **Where it is applied.** Four places offered a habit for today. Each now keeps the pending
  ones and takes its three after the filter, not before it.

  | Place | Its candidates | Door | Before | After |
  |---|---|---|---|---|
  | the daily plan, first slot | every active habit, ranked (`HabitsService.get_at_risk_habits_for_user` ranks all of them by a priority that being at risk raises; it is not an at-risk read) | `GET /api/context/next-action` | the first three of the top five | the first three pending of the whole ranking |
  | the daily plan, daily-habits slot | `daily_habits` not in the first slot | the same | the first three, while they fit the day | the first three pending, while they fit |
  | the schedule, at-risk item ("Protect your N-day streak!") | `at_risk_habits` | `GET /insights/hub/right-now` | the first three | the first three pending |
  | the schedule, streak item ("Maintain your N-day streak") | `daily_habits` | the same | of the first three, those not at risk | of the first three pending, those not at risk |

  Each method has a staged second door, Askesis' wrapper, which no route reaches.
- **A failed read.** The plan offers no habit from either slot, logs one warning and still
  answers, as a slot whose read fails contributes nothing. The schedule fails its answer, as it
  does when its events read fails. Neither falls back to the unfiltered list.
- **The reads added.** When this row merged, `habit_items_for_day` issued two statements and
  one more for each habit that recurs on the day: the user's alive habits, their adherence
  rows, and one completions read per occurrence. A method whose user has no candidate (no
  ranked habit and no daily habit for the plan; no at-risk habit and no daily habit for the
  schedule) does not call it. Counted on the live graph, read-only, after the context is built:

  | Method | The live user with four habits | Each live user with no habit |
  |---|---|---|
  | the daily plan | 12 statements before, 18 after | 10 before, 10 after |
  | the schedule | 1 before, 7 after | 1 before, 1 after |

- **What that read cost at scale, and what the day read costs now.** One completions read
  for each habit that recurs on the day grows with the habits a user has, paused ones
  included, and since this row the plan and the schedule both make it. The review of this
  row found it in its third round, once the calendar read every alive habit. Between this
  row and the next (#1903) the day read asks once for the day's completions of every habit
  that recurs on it (`HabitsCompletionService.get_completions_for_habits`), so it is three
  statements whatever the number of habits: the alive habits, their adherence rows, the
  day's completions. A user with no habit that recurs on the day costs no completions read,
  and a day holding more than a thousand completions costs one more statement for each
  further thousand: the read walks its pages, so no habit is left out of the answer.
  Measured on the integration graph, one active daily habit beside N paused daily ones,
  statements for the day read, the plan and the schedule:

  | N | When this row merged | Now |
  |---|---|---|
  | 4 | 7, 18 and 8 | 3, 14 and 4 |
  | 100 | 103, 114 and 104 | 3, 14 and 4 |
  | 500 | 503, 514 and 504 | 3, 14 and 4 |

  At N = 500 one run on a local container took 1.95 s, 2.41 s and 2.07 s before and 0.24 s,
  0.48 s and 0.24 s now (the review's own run of the plan and the schedule: 1.05 s and
  0.68 s). On the live graph (read-only, 2026-12-22 before and 2026-12-23 after) the user
  with four habits costs 3 statements for the day read where it was 6, 15 for the plan
  where it was 18 and 4 for the schedule where it was 7; each user with no habit 1, 10 and
  1, as before. Every answer is equal before and after for the three users: the day read
  for yesterday, today, tomorrow and the three days around the one stored completion (the
  habit reads done on its day and pending beside it), the plan and the schedule.
- **The one read answers what the per-habit reads answered.** It is the calendar's own
  read asked for many habits at once: a completion counts for the habit it names, its
  instant compared with the zone's day on the stored clock, the node read by the same mapper
  and its day decided by the same test in Python. Measured end to end on the integration
  graph, old source against the new, in `America/Vancouver`, `UTC` and `Asia/Tokyo`, for
  the day, the day before and the day after: a completion stored as a string with no
  offset, with `+00:00`, with `Z` or with the local offset, as a native zoned or local
  value, or as a bare-day string, made at 00:30 or 23:30 on the day, at 23:30 the day
  before or at 00:30 the day after; a completion with no owner edge; another user's
  completion naming the habit. Every item is equal. A completion a read refuses fails the
  day read in both, and so does the calendar's last day for a user with a habit that recurs
  on it. The habits' window read
  (`HabitsBackend.get_habit_window_completions`, the one adherence is derived from) was
  measured beside it and not used. It agrees on every stamp a writer stores, but it is
  owner-scoped: a completion counts there when the habit's owner owns it. The calendar's
  four readers of "done on the day" (the day read, the item-details modal's stamp, the
  complete door's read of the day and the week grid) count a completion for the habit it
  names, so moving one of them would have left a chip, the modal it opens and the door
  behind it able to disagree. No writer produces a completion the two rules read
  differently, and the live graph holds none (one completion, owned by its habit's owner).
  The week grid still reads once per habit (10, 106 and 506 statements for the same three
  learners); the month grid reads no habit. The owner scope and the week grid's reads are
  finds of that change and are not changed by it.

- **Each state, measured.** One learner for each state on the integration graph, the habit
  created at the real door and dated by typed `SET`s, completions recorded by the habits' own
  writer, the clock travelled to a Wednesday at noon, the same Wednesday at 23:45 (UTC is on
  Thursday) and the Saturday after, in the app default zone.

  | State | The calendar says | Before | After |
  |---|---|---|---|
  | daily, done today (kept once in six weeks, or every day for a month) | done | offered by the plan; "Protect your 1-day streak!", or "Maintain your 31-day streak" | not offered |
  | daily, never done, done yesterday, or done at 23:30 yesterday (already Wednesday in UTC) | pending | offered | offered |
  | daily, done at 23:30 today, read at 23:45 (Thursday in UTC) | done | offered | not offered |
  | weekdays, on the Saturday; weekends, on the Wednesday | no occurrence | offered by the plan, and by the at-risk item as overdue | not offered |
  | weekly, every two weeks: on its day | pending | offered | offered |
  | weekly, every two weeks, monthly: off its day | no occurrence | offered by the plan every day; by the at-risk item when overdue | not offered |
  | schedule ended yesterday; starts tomorrow | no occurrence | offered by the plan and by the streak item | not offered |
  | schedule ends today | pending | offered | offered |
  | one-time, begun today | pending | offered by the plan | offered by the plan |
  | one-time, begun six weeks ago | no occurrence | offered by the plan every day | not offered |
  | custom (three days a week); no recurrence stored | no occurrence, on any day | offered by the plan every day; by the at-risk item when at risk | not offered |
  | paused | an item, pending (the calendar reads paused habits) | not offered: not among the active habits | not offered |

- **What follows from the rule being the calendar's, measured.**
  1. An overdue weekly, every-two-weeks or monthly habit is offered on its own day only.
  2. A habit of custom recurrence, and a habit with no recurrence stored, is offered by neither
     method on any day: the calendar's generator projects no occurrence for either. No live
     habit is in either state. The at-risk rule still reads a habit with no recurrence as due
     every day ([§ Row 3, measured](#row-3-measured-2026-12-22-1899), 3), so such a habit can
     be at risk and never offered.
  3. A one-time habit is offered on the day it began and on no other.
  4. A habit completed through the calendar's own per-day door (`POST /cal/habit/{uid}/complete`,
     the one page control that records a completion) by a user west of UTC read pending on
     that day when this row merged, so it stayed offered. The defect was the parse of a bare
     day, corrected between this row and the next (#1902; the record is in
     [utc-instants-arc.md](../utc-instants-arc.md) § PR 7): the day reads done in the user's zone
     and the habit is no longer offered.
- **For row 4a, a measurement.** "Done today" is already derivable at both depths: the row both
  builds read for each habit (`HabitAdherenceRow`) carries the window's completion stamps. "Due
  today" is the calendar's generator, a method on `CalendarService` over a `Habit` model; the
  same row carries its four inputs (the recurrence, `started_at`, `created_at`,
  `recurrence_end_date`), so knowing it at both depths takes moving that generator's day test
  into a pure function the calendar and the populator both call, and accepting a context read
  up to five minutes older than the calendar's fresh one.
- **The three live users, read-only, before the change and after it** (2026-12-22, 12:39 in
  `America/Vancouver`). One user owns four habits: active, daily, no start or end date, one
  completion in all (in September). The other two own none.

  | For the user with habits | Before | After |
  |---|---|---|
  | the calendar's rule today | all four pending | the same read |
  | the daily plan | three habits in the first slot and the fourth in the daily slot; 205 minutes, utilization 0.6833333333333333 | the same four, the same minutes |
  | the schedule card | one overdue task and three habits to protect; no streak item, all four being at risk | the same |
  | statements, the plan and the schedule | 12 and 1 | 18 and 7 |

  For each of the other two users both methods answer what they answered, with the same
  statements. No page shows a new number today. The first difference a live user would see is
  on a day one of the four is completed: the plan stops listing it and the card stops saying
  "Protect your streak" for it at the next read. Completed from a page, in this zone, it stayed
  listed until the parse was corrected (4 above).
- **The tests:** one learner per state at the three instants: the calendar's verdict (the
  premise), then the plan and the schedule offering the habit only when it is pending. A learner
  with seven daily habits, two done today: the slots take the first three pending. A learner
  over HTTP at the run's clock: `GET /api/context/next-action` and the "right now" card name
  the habits, and name none once each is completed at `POST /api/habits/track`. Eight of those
  thirteen failed on `5274e6882` (the other five are premises). A learner whose one active
  habit is older than a hundred paused ones: the calendar reads it and both methods offer it;
  it failed while the calendar read a page, and passed there with ninety-nine. The module makes
  `America/Vancouver` the app default zone whatever the run's environment names (run under
  `SKUEL_TIMEZONE=Asia/Tokyo`, it passes; with that pin removed, eight fail). Every travelled
  test hands the clock a number, so the process stays on UTC, as the app's is: an aware
  datetime handed to `time_machine.travel` moves the process's zone with the clock, and a
  completion recorded at 23:30 in Vancouver is then stored at 23:30, not at 07:30 UTC the day
  after. The tests were first written that way, and the review's second round found it; every
  state reads the same with the process on UTC, the calendar door's three zones too. The callers over a stubbed
  calendar: one read per call, for the zone's day (23:30 and 00:30 in `America/Vancouver`,
  00:30 in `Asia/Tokyo`); the first three pending of each candidate list; no read with no candidate; the plan still answering,
  with its tasks planned and one warning logged, when the read fails, and the schedule failing;
  and the reader of the day stamp. Fourteen of the 21 failed on the old callers (five hold the
  new reader, two a user with no habit). Row 3's two reader tests stand on one Wednesday, on
  which the habits are created, so "weekends" is the daily habit not offered whatever day the
  suite runs: both failed on `5274e6882`. Its plan test no longer needs the first slot to leave
  a daily habit out: three daily habits are due that day, every habit there ranks the same, and
  which three the first slot names is the read's order. That the daily slot is reached for
  certain is the seven-habit learner's to show. Each control failed once on purpose: the source (the
  filter removed from each of the four places; the cut taken before the filter in each; a done
  occurrence read as pending; the day taken from the UTC date, and from the host's clock, in each method; the calendar read
  twice; the read made with no candidate in each method; the ranking asked for five habits; the
  schedule swallowing the failure; the plan offering the unfiltered habits on a failure, not
  logging it, or failing) and the instrument (the stub answering every habit pending, the
  failing stub answering; the habit done today seeded without its completion, the Saturday
  moved to a Friday, the table expecting "weekends" on a Wednesday, one habit left uncompleted
  over HTTP, the seven-habit learner completing none; the clock travelled by an aware datetime,
  under which the two host's-clock controls passed). The controls on the read's count, on its
  failure and on the ranking's reach are the stubbed tests' alone: a real calendar does not
  fail on request. The other thirteen source controls were run against the real graph too, and
  twelve failed there. The one that passed is the streak item's cut taken before the filter: every
  habit of the seven-habit learner is at risk, so the streak item is empty either way. The
  order of a cut is held by the stubbed tests, where the order of the list is the test's; on
  the real graph it is the match's.

Where the census differs from this ledger as it was written:

1. The plan's first slot is not an at-risk read. `get_at_risk_habits_for_user` ranks every
   active habit of any cadence and the slot took the first three of its top five. The row's cell
   and [§ Row 3, measured](#row-3-measured-2026-12-22-1899) are corrected. So that a pending
   habit ranked sixth is in reach, the slot now asks for the whole ranking; the ranking already
   built every active habit before it cut.
2. The cell named three places and there are four. The schedule's at-risk item offered a habit
   done that morning with "Protect your streak", a weekends habit on a Wednesday and a weekdays
   habit on a Saturday. The ruling's sentence covers it and it is built.
3. Three more rules for "due today" stand beside the calendar's: the read behind
   `GET /api/habits/due-today` (`HabitsSearchService._filter_due_today`, which no page calls),
   `Habit.should_do_today` behind `get_actionable_habits_for_user` (no caller), and the
   cadence test in `core/models/habit/adherence.py`. The first two answer "due" for nearly
   every state in the table above that is not done today. This row adds no rule and removes
   none; they are filed.
4. Two names say "at risk" for what is not: the plan's priority line "Maintain N at-risk habit
   streaks" counts the first slot's habits, and `next-action` returns the plan's first three
   habits under `recommended_action.at_risk_habits`. Neither is changed here; both are filed.
5. The streak item takes its first three daily habits before it leaves out the at-risk ones,
   as before, so three at-risk daily habits ahead of a fourth that is not leave the item empty.
   Filed, not changed: the row changes how a slot is ordered or cut only as far as skipping
   requires.
6. No reader offers a habit from a standard context at a live door.
7. The calendar's alive read was a page, and the context's is not: see "The calendar reads
   every alive habit" above. No live user is near a hundred habits (the most is four).

**Lesson:** a slot was named for the method it calls, and the method's name said less than what
it returns. This ledger, the hub's document, three files of its skill and the facade's own
docstring called the plan's first slot "at-risk habits"; one learner per state showed it
offering every active habit, the one ended yesterday and the one-time habit from six weeks ago
among them. Before a filter is put on a list, read
what the list holds in each state, through the real services: the name of its source is a
claim.

## Row 4a, measured (2026-12-23, #1904)

`main` was at `5274e6882` when the two candidates were measured and at `abb3d70f6` when the
ruled rule was built: rows 4b, #1902 and #1903 merged between.

- **The class holds 146 fields.** The `# STAGED:` marks cover the same 47. No field, statement,
  key or populator line was added, and `calculate_current_workload` is unchanged: the score
  counts the active tasks, today's events and the daily habits, as row 3 left it. (Since
  #1919 it counts what is left of today: [§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919)).
- **The rule built.** In `ScheduleIntelligenceMixin._calculate_available_minutes`, the one
  place the schedule's free minutes are computed: the horizon (eight hours from now) less the
  minutes the user's events take of it, capped at the day's minutes
  (`available_minutes_daily`), never below 0. Before, the workload score's share of the horizon
  (`int(horizon × score)`) was taken as well. The free minutes have one reader: each task and
  habit of the "right now" card is marked "fits your time" or "longer than the time you have"
  against them. The score keeps its two other reads in the method: a rest recommendation at 0.9
  or more, and "low" energy above 0.7.
- **The candidates measured.** 41 states built by hand (the default 60-minute day with one to
  five daily habits of 5, 15, 30 and 60 minutes, and of no stored duration; four tasks; three;
  a task, an event and two habits; a 300-minute day, realistic and heavy; a backlog of 19 tasks
  with none due; days of 0, 10, 50, 90 and 480 minutes; the same days with habits done or not
  due left out), each put through the own code of the 23 answers that read the score or the
  free minutes, under the rule as it was and five others: 5,658 answers. The first given
  candidate: a daily habit weighs its stored minutes (15 when it stores none) where a task and
  an event stay one item of 15. The second: the share the schedule takes leaves habits out.
  The third, found by the measurement: the schedule takes no share.
- **Why neither given candidate was built.**
  1. The case that raised the row is four daily habits of 15 minutes, or of no stored
     duration, on the default day: the card says "Take a Break", then offers three habits each
     marked "longer than the time you have". The first candidate does not move it, by exact
     value: four habits of 15 minutes are 60 of 60. It moves only a learner whose habit stores
     a duration other than 15, and it needs a key on the adherence row and a new field (147),
     which then weighs one kind of item in minutes and two in counts. On the heavy day it lowers the
     score under the rest threshold while the free minutes stay 0: six rows all "longer than
     the time you have" and no rest row to say why. On a 0-minute day a 5-minute habit reads
     33% and the answer carries "You have capacity for more challenging work".
  2. The second candidate fixes that case and leaves the same defect for tasks: four open
     tasks on the default day, two of them due today, and both are marked "longer than the
     time you have" though nothing takes the time but the tasks. It also adds a second
     formula that is almost the first, beside the one workload authority.
  3. The share was charging an item for the time the schedule then offered it in: a task or a
     habit once as an item of the score and again by not fitting; an event twice, by its real
     minutes and as an item (two events of 120 minutes on a 480-minute day took 270). The cap
     at the day's minutes hid it until the score was near 1.0, where it set the free time to 0.
     That the day is full is already said, by the rest recommendation.
- **The states, before and after, on the build.** The 41 states and four added for row 4b's
  rule (a habit done today, which the score counts and no row offers), each with the old rule
  kept in the instrument beside the real method. The free minutes rise in 23 states, are
  equal in 22 and fall in none; 44 marks in 15 states turn from "longer than the time you
  have" to "fits your time"; the rows of every card are the same rows in the same order; no
  other answer moves.

  | State | Score | Free minutes before | After | The card before | After |
  |---|---|---|---|---|---|
  | 60-minute day, four daily habits (the case that raised the row) | 1.0 | 0 | 60 | rest, then three habits "longer than the time you have" | rest, then the three habits "fits your time" |
  | 60-minute day, four open tasks, two due today | 1.0 | 0 | 60 | rest, then the two tasks "longer" | rest, then the two tasks "fits" |
  | 300-minute day, 12 open tasks (3 due today), events of 60 and 30 minutes, five habits | 0.95 | 0 | 300 | rest, then every task and habit offered "longer" | rest, then each of them "fits" |
  | 300-minute day, six open tasks, one event of 60 minutes, four habits | 0.55 | 156 | 300 | five rows, all fitting | the same |
  | 480-minute day, two events of 120 minutes | 0.0625 | 210 | 240 | empty | empty |
  | 50-minute day, three open tasks, none due today | 1.0 | 0 | 50 | rest | rest |
  | 10-minute day, one daily habit | 1.0 | 0 | 10 | rest, the habit "longer" | the same: the card reads every habit as 15 minutes |
  | 0-minute day, one daily habit | 1.0 | 0 | 0 | rest, the habit "longer" | the same |
  | 60-minute day, four daily habits, all done today | 1.0 | 0 | 60 | rest alone | rest alone |

- **What moved in the 41 states between the two commits: nothing.** Run on `abb3d70f6` with the
  clock stood where the first measurement ran, 0 of the 5,658 answers differ. Run at another
  hour, 10 differ, all the order of one card in two states: the hour's slot ranks a task above
  a habit in the morning and under it in the evening. That is the instrument's clock, so the
  probe travels to one instant.
- **The "overloaded" alert is deleted.** It was raised above a score of 1.5, and the score is
  capped at 1.0: in no measured state did it fire, and handed 1.6 by hand its reader did. Gone
  with it: the branch of the health view's recommendations that answered it, and the two keys
  of `ContextAlert` it alone set (`workload_score`, `capacity`). The census found no page,
  script, test or document naming the alert, its message or either key. A capped score cannot
  know "by 50%"; the door that holds an uncapped count already says it (`GET
  /api/context/next-action`: "Today's plan needs N minutes — more than the time available").
- **The alert line reads "Workload at daily capacity".** `ResponseGenerator.build_llm_context`
  says it when `is_overwhelmed` is true, which is a score of exactly 1.0, two lines under
  "Current Workload: 100%" and "Capacity Available: 0%". At the cap the context knows the day
  is full and cannot know it is more than full; the search banner already calls the same score
  "at your daily capacity". The flag keeps its name and its rule. The string was in one source
  line, four test sites in three files and this ledger: no template, script or other document.
- **What each door answers.**

  | Door | Before | After |
  |---|---|---|
  | `GET /insights/hub/right-now` | a task or habit marked against the horizon less the events less the score's share | marked against the horizon less the events; the same rows, order and rest recommendation |
  | the Askesis ask routes, FULL tier, at a score of 1.0 | "Workload overwhelming" under `--- Alerts ---` | "Workload at daily capacity" |
  | `GET /api/context/analysis`, `GET /api/context/health` | the three alerts a context can raise; the fourth unreachable | the same three; a `ContextAlert` holds `type`, `severity`, `message`, `item_count` |
  | every other reader of the score (the search banner, the dashboard, the summary, the life-path momentum, Askesis' two workload lines and its "add challenge" action) | | unchanged |

  Method 8 has a staged second door, Askesis' wrapper, which no route reaches.
- **The three live users, read-only, before the change and after it** (01:43 and 01:57 UTC on
  2026-12-23, the same hour of the evening before in `America/Vancouver`).

  | User | Day, score | Free minutes | The card | Analysis alerts; health | Askesis' lines |
  |---|---|---|---|---|---|
  | the user with habits | 300 minutes, 0.25 (one open task, four daily habits) | 300, 300 | one overdue task and three habits to protect, each fitting | overdue tasks (1), at-risk habits (4); "fair", two recommendations | "Current Workload: 25%", "Capacity Available: 75%", no alert |
  | the second, the third | 60 minutes, 0.0 | 60, 60 | empty | none; "fair", one recommendation | 0%, 100%, no alert |

  Every answer read is equal before and after for the three: the free minutes, each row of the
  card with its score, the alerts of the three context doors, the health view, the two lines
  and the banner. The old rule and the new give the same minutes for each of them, computed
  from one calendar read: no live user's score is near the cap. No page shows a new number.
- **The tests.** The method over a stubbed calendar: the score takes no minutes at 0.0, 0.25,
  0.9 and 1.0; what the events leave is capped at the day's minutes (the cap met, not met, a
  10-minute and a 0-minute day); events that fill the horizon leave 0. A day finalized as the
  builder finalizes it: four daily habits pending today, and four open tasks with two due
  today, each offered row fitting and rest first; a 10-minute day's habit still too long;
  events that leave 20 minutes fit a habit and not a task. Ten of those fourteen failed on
  `abb3d70f6`. On the integration graph, through the real doors and the real build, at a
  Wednesday noon in `America/Vancouver`: a learner with four open tasks (two due that day) has
  the day's 60 minutes and both tasks fit; a learner with a task, a daily habit and an event
  from 12:20 to 20:00 has 20 minutes, the habit fits and the task does not; the card over HTTP
  says so for both; and row 3's learner with four daily habits has 60 minutes and three
  fitting habits under the rest row. Four of those five failed on `abb3d70f6` (the fifth is
  the premise). The summary's alerts and the health view's recommendations at 0.25, at 1.0 and
  handed 1.6, and the alert's four keys: four of nine failed. The three tests of the alert
  line were moved to the new words and failed until the source said them. The new module
  makes `America/Vancouver` the app default zone whatever the run's environment names (run
  under `SKUEL_TIMEZONE=Asia/Tokyo` it passes; with the pin removed, every test errors), and
  travels by a number, checking that the process clock reads UTC. Each control failed once on
  purpose. The source: the share taken again, half of it, or only at the cap; the events
  ignored; no cap; the cap applied before the events; the day's minutes subtracted; the alert
  back; its two keys back; the old words back; the capacity line said for a blocked learner.
  The instrument: the habits not pending, three habits where the day wants four, no task due
  today, the long event an hour long, the troubled context with nothing overdue, the clock
  travelled by an aware datetime. Two of the source controls (the events ignored; the share
  taken at the cap) and four of the instrument's (the event's length, the tasks' due day, the
  zone pin, the aware datetime) were run against the real graph.

Where the census differs from this ledger as it was written:

1. The ledger put every Askesis read of the score behind the ask routes. Two are: the context
   block's two workload lines and the "add challenge" suggested action. The others (the
   "Increase challenge level" recommendation, the state score, the sustainability and overload
   figures, the summary's workload, the "High workload detected" insight) sit behind four
   facade methods that nothing calls. The table in
   [§ Row 3, measured](#row-3-measured-2026-12-22-1899) is corrected.
2. The cell gave two candidates. The rule built is a third, which the two measured states
   where both are wrong admitted (four tasks on the default day; the heavy 300-minute day).
3. [§ Row 3, measured](#row-3-measured-2026-12-22-1899), 6, read the free minutes going from
   60 to 0 as a habit's cost. Four tasks did the same before row 3, and an event was charged
   twice. The share was the defect, whatever the item.
4. No test held the share. The class that pins the method is named for the calendar and ran
   every case at a score of 0.0; with the third rule put in place of the method, every test
   that touches the schedule passed.
5. The score still counts a habit done today: four daily habits, all done, read 1.0, "Take a
   Break" and "at your daily capacity", on a card that offers no habit. Whether it should is
   not this row's. What it would take is measured in
   [§ Row 4b, measured](#row-4b-measured-2026-12-22-1901) ("For row 4a, a measurement"), which
   stands as written.
6. Measured under every rule and not changed here, each filed: the score counts every open
   task against one day, whatever its due date (a backlog of 19 tasks with none due today
   reads "near your daily capacity"); a 0-minute day with nothing reads "Capacity Available:
   100%"; the banner says "1 active items"; the card reads every habit as 15 minutes and
   every task as 30; a completed event dated today still counts in the score; and the daily
   plan warns "Very full schedule" to a user with nothing, whose plan is 60 minutes of
   learning on a 60-minute day. Three of these are closed by the ruling of 2026-12-24 (the
   open tasks due later, the banner's "1 active items", the completed event): [§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919).

**Lesson:** the question named the number, and the wrong answer came from one reader of it.
Both given candidates changed what is counted or what is charged; measured through every
reader, the first left the case that raised the row where it was by exact value and the second
left it standing for tasks. Before changing what a number counts, run each of its readers
under the change, on the state that raised the question and on its neighbour in another
domain: the defect may be in what one reader does with the number.

## Row 5, measured (2026-12-23, #1906)

`main` was at `3b5359004`.

- **The type probe, for the four at once:** 15 errors in ten files: the eight production
  reads the census counted (`at_risk_goals` four, `goal_deadlines` two, `task_priorities` one,
  `this_week_task_uids` one), one read in the class's own method (`get_goals_nearing_deadline`,
  of `goal_deadlines`), five accesses in tests (two keyword arguments in contexts built by
  hand, three attribute reads) and one error that follows from another on its line. No write.
  A control, `today_task_uids` stripped beside the four, showed 17
  errors of its own. A scan of the tracked Python for the four names as string constants found
  none. This row adds a fifth read of `at_risk_goals` (`predict_future_state`).
- **The class holds 146 fields.** The `# STAGED:` marks cover the same 47. Of the comments row 0
  marked "Nothing writes", two remain, on `recently_mastered_uids` and `resolved_choice_uids`.
- **The rule and the carrier, per field.**

  | Field | Rule | Carrier | Depth |
  |---|---|---|---|
  | `goal_deadlines` | each active goal's target date; a goal with none is absent | two keys, `start_date` and `target_date`, on the row both statements already return per goal (`GoalPaceRow`), read by `populate_goal_pace` | both |
  | `at_risk_goals` | the active goals with a target date whose progress is under the share of their time already used, or whose date has passed | the same row and method; the verdict is `core/models/goal/pace.py::goal_at_risk`, as of today in the user's zone | both |
  | `this_week_task_uids` | tasks due from Monday to Sunday of the week today is in, the user's zone, whatever their status | one `collect` beside today's in each statement; `$week_start` and `$week_end` from `today_and_week_params` | both |
  | `task_priorities` | each open task's priority as a number: HIGH 1.0, MEDIUM 0.5, LOW 0.25, none 0.5 (`score_priority_level`) | the rich build's task rows (`populate_entities_rich`); no statement change | rich |

  "Active" for a goal is status `active`: a paused, cancelled or achieved goal joins neither goal
  field. "Open" for a task is status draft, scheduled, active or blocked, the set
  `active_task_uids` carries; every open task has a rich row. A unit test names every member of
  `Priority` and a task with none, so a member added later fails it; `score_priority_level`
  itself raises on one.
- **The pace rule** (`core/models/goal/pace.py`, beside the Goal model as the habit's adherence
  is beside the Habit's). The share of a goal's time used is 0 with no start date, 1 when the
  span from start to target is no day long, else elapsed days over total days, held between 0
  and 1. A goal is behind when its progress, as a fraction, is under that share: by any amount,
  with no band. It is at risk when it has a target date and is behind, or the date has passed;
  on the target day the date has not passed and the share is 1, so anything short of done is
  behind. A progress that is not a finite number is no progress, as `Goal.calculate_progress`
  reads it, in the model's verdict and in the populator's.
- **Exactly on pace is not behind, whichever writer stored the progress.** Progress and share
  are compared as fractions, and two fractions within a billionth of each other, relative to
  their size, are one figure (`SAME_FIGURE` in the module). That is float rounding and not a
  band: one day of a hundred-year span, or one task of a tally of a hundred thousand, moves a
  figure by thousands of times more. Two edges make it necessary, one in each direction.
  Seven days of fifty is 0.14, and the percent made from it is 14.000000000000002, which on
  `3b5359004` put a goal exactly on its pace behind it on the Goals page: that comparison
  misjudged 68 of the 13.6 million states of a percent typed by the half point on spans of up
  to 366 days. A tally writes
  `completed / total * 100`, and one of three, read back over a hundred, is
  0.33333333333333326, under a third: a strict comparison of fractions, which this row's
  first head had, put 4,797 of the 54,462 exactly-on-pace states of a tally of up to 40 behind,
  where `3b5359004` had none (the review found it). With `SAME_FIGURE` the rule agrees with
  exact integer arithmetic on all 58 million tally states and all 13.6 million typed ones. A
  unit test runs every tally of up to 40 on every span of up to 366 days it can be exactly on
  pace in, and the day after, when the goal is behind.
- **One rule, and who reads it.** Eleven places answered "is this goal in trouble" before this
  row, and `predict_future_state` a twelfth. The rule's readers are now: the populator (the two
  fields); `Goal.is_on_track()` and `Goal.expected_progress_percentage()`, and through them the
  Goals page (`/goals`); the "Behind schedule" line of `_PredictiveMixin._identify_risk_factors`,
  the list `GET /goals/risk-assessment` (`assess_goal_risk`) and `GET /goals/predict-success`
  answer with; the "Slow progress rate" line of `GoalsProgressService.identify_risk_factors`,
  the completion forecast's list (no door); and `predict_future_state` (no door), which splits
  the dated active goals by `at_risk_goals` and states the daily progress an at-risk goal needs
  in percent points (it took a fraction from a hundred, so a goal 99% done would have read as
  needing a hundred points). "identify_risk_factors" in this row's first wording
  named both functions. `risk_level`, `success_probability`, `trend` and `recommended_actions`
  are the prediction's and are not touched. Six places were left as they were. Five are open;
  the sixth reads the goal since #1907 ("The analytics goal numbers read the goal", at the
  foot of this section):
  1. `assess_goal_risk`'s `risk_level`, from the success probability: "high" for 19 of the 20
     seeded goals, the achieved goal and the goals on their pace among them.
  2. The completion forecast's `on_track` (`_analytics_mixin.py`, three sites): active and at
     10% or more. For a goal three points behind it says on track beside the list's "Slow
     progress rate".
  3. `UserStateAnalyzer._assess_risks`: `progress < 25` on a fraction, so every active goal
     counts and `goal_risk` is 1.0 (no route).
  4. `assess_goal_achievability`'s "Goal is overdue", at days remaining of 0 or less: a goal
     with no target date gets it, and a goal on its target day (facade only).
  5. The profile-hub goal stats: at risk under 30%, on track from 50% (no route).
  6. `AnalyticsMetricsService.calculate_goal_metrics`: it reads a `progress` attribute `Goal`
     does not have, so every goal reads 0. Measured at its door,
     `GET /ui/analytics/view?analytics_domain=goals` over a five-month range: "Active Goals 15,
     On Track 0, At Risk 15, Avg Progress 0.0%" for the learner whose fifteen active goals run
     from 0% to 99%. Built in #1907: each number reads the goal.

  `UserContext.get_stalled_goals` (active and under 10%) is a different question and stays.
- **Status, where each reader has it.** The two fields hold active goals. The two risk reads'
  line is status-free: a cancelled and a paused goal behind their pace say "Behind schedule",
  as they did. The Goals page reads open goals, a paused one included. Neither is changed.
- **Each reader, its depth and its door, before and after** (the seeded learners below):

  | Reader | Depth | Door | Before | After |
  |---|---|---|---|---|
  | the sidebar's Goals dot (`goals_status_args`) | rich | `GET /api/sidebar/badges` | at-risk count 0: "warning" when a goal is under 10%, else "healthy" | "critical" for any goal at risk. One goal ten points behind: healthy to critical. The twenty goals: warning to critical. One goal ahead, and no goal: healthy |
  | `ContextualGoal`, by `get_advancing_goals_for_user` | rich | `GET /api/goals/advancing`; the daily plan's goal slot, so `GET /api/context/next-action` | `days_to_deadline` null, `is_at_risk` false, urgency 0 | both filled. The plan's two goals go from the nearly done goal due tomorrow and the goal ten points ahead, to the nearly done goal and a half done goal a day past its date |
  | the same, by `get_stalled_goals_for_user` | standard | `GET /api/goals/stalled` | null, false | the untouched goal: 40 days, at risk; the goal that starts today: 40 days, not at risk |
  | the same, by `get_achievable_goals_for_user` | standard | `GET /api/goals/achievable` | null | the nearly done goal: 1 day, not at risk |
  | the schedule's tasks due today | rich | `GET /insights/hub/right-now` | every task 0.5; the first three of the list, a finished task among them | each open task its own number; the open ones, ranked, then three |
  | `Goal.is_on_track()` | the page's own read | `/goals` | the goal exactly on pace at seven days of fifty: wobbly, "Behind" | on track |
  | `_identify_risk_factors` | by uid | `GET /goals/risk-assessment`, `GET /goals/predict-success` | "Behind schedule" from more than 4.05 points behind an uncapped expected figure, and always on a span no day long | from any amount behind; never for a goal that is not behind |
  | `identify_risk_factors` (the forecast) | by uid | none (facade and tests) | "Slow progress rate" under 8% whatever the dates | when behind |
  | `assess_goal_achievability`, `get_schedule_aware_next_goal` | their caller's | none (facade only) | never flagged | the first adds "Flagged as at-risk in user context" for a goal in the field, the second adds 0.1 to its score |
  | `predict_future_state` | its caller's | none (Askesis facade) | both lists empty | the dated active goals, split by the field |
  | `get_goals_nearing_deadline` | its caller's | none (`AskesisService.analyze_user_state`, which no route calls) | `[]` | active goals due within 30 days, a passed date included |
  | the profile-hub stats' `completed_this_week` | standard | none | 0 | the tasks due this week that are completed |

  No page calls the three `/api/goals/*` reads, the two risk reads or
  `/api/context/next-action`: what a page shows of this row is the sidebar dot, the "right now"
  card and the Goals page's edge.
- **The sidebar dot, said plainly.** A goal at risk turns the Goals dot red, and the rule has no
  band: a dated goal one day old with no progress is at risk. Measured: the learner whose one
  goal is ten points behind at half its time reads "critical" where it read "healthy". No
  threshold was added and the dot's three levels are as they were (ruled 2026-12-23).
- **The goal states, on one Wednesday at noon** (`America/Vancouver`; each goal created at the
  real door forty days earlier and running to forty days later unless its row says otherwise, so
  half its time is used; progress written through the progress door). The risk reads' line is
  the same at both doors.

  | Goal | Status | At risk | "Behind schedule" before | After |
  |---|---|---|---|---|
  | 60% | active | no | no | no |
  | 50%, exactly on pace | active | no | no | no |
  | 47%, three points behind | active | yes | no | yes |
  | 40% | active | yes | yes | yes |
  | untouched | active | yes | yes | yes |
  | 14% at seven days of fifty | active | no | no | no |
  | two of three by a tally (66.66666666666666%), forty days of sixty | active | no | not run | no |
  | no target date, 50% | active | no | no | no |
  | no start date, 20% | active | no | no | no |
  | no start date, a day past its date, 50% | active | yes | no | no |
  | starts today, 0% | active | no | no | no |
  | due today, 50% | active | yes | yes | yes |
  | due tomorrow, 50% | active | yes | yes | yes |
  | due tomorrow, 99% | active | no | no | no |
  | a day past its date, 50% | active | yes | yes | yes |
  | starts and ends today, 50% | active | yes | yes | yes |
  | starts and ends today, 100% | achieved by the progress door | not active | yes | no |
  | twenty days past a twenty-day span, 100% | achieved by the progress door | not active | yes | no |
  | achieved a day past its date | achieved | not active | no | no |
  | cancelled, 40% | cancelled | not active | yes | yes |
  | paused, 40% | paused | not active | yes | yes |

  The two doors gain the line for the goal three points behind and lose it for the two done
  goals: both seeded and measured on the old source and on the build.
- **The "right now" card's loop.** It took the first three of `today_task_uids`, which holds a
  task by its due date alone, and scored each 0.5. Two defects, both fixed at the loop
  (`ScheduleIntelligenceMixin._get_task_schedule_recommendations`); the statement behind
  `today_task_uids` is unchanged. Of the tasks due today the loop keeps the open ones (in
  `active_task_uids`: draft, scheduled, active or blocked), ranks them by `task_priorities`
  (a task the map does not hold ranks as 0.5), keeps tasks of one priority in the list's
  order, then takes three. Measured through the real build:

  | Learner | Before | After |
  |---|---|---|
  | three tasks due today, one of each priority | three rows at 0.5, overall 0.69 each | high 1.0, medium 0.5, low 0.25, in that order |
  | three low-priority tasks, then one high-priority | the three low; the high-priority task never offered | the high-priority task first, then two of the low |
  | four low-priority tasks and three high-priority (the test's learner now) | not run | the three high-priority |
  | one open task with no priority, one completed, one cancelled, all due today | all three offered as "Scheduled for today" | the open one |

  The other readers of `today_task_uids`, and what each does with a finished task: the
  principles planner and the journal's grounding projection keep the open ones; the profile-hub
  stats count the completed ones on purpose; `GET /api/context/dashboard`'s `today_count` counts
  them all (3 for the learner above, who has one open) and `UserStateAnalyzer`'s `due_today`
  does the same by its code (no route, not run). The last two are filed, not changed.
- **The week.** Monday to Sunday of the week today is in, in the user's zone, by due date,
  whatever the status. Seeded: tasks due Monday, Sunday, the Sunday before and the Monday after,
  one with a scheduled date in the week and no due date, one with no dates, and completed and
  cancelled ones. On the Wednesday the field holds the four due Monday or Sunday (two of them
  finished) at both depths. On the Sunday at 23:30 there, when the UTC day is already Monday, it
  holds the same four; at 00:30 on the Monday it holds the one due that Monday.
- **The statements and the plan cache.** No statement and no section was added.

  | Statement | Depth | Before | After | Five runs on the build, ms |
  |---|---|---|---|---|
  | the registry's `tasks_and_goals` | rich | 11,783 characters | 12,309 | 2240, 5, 5, 8, 3 |
  | `CONSOLIDATED_QUERY` | standard | 8,885 characters | 9,419 | 1176, 3, 3, 2, 2 |

  `tasks_and_goals` is still the registry's largest; the next is `principles_and_choices` at
  11,662. The plan-cache guard passed on the old source and on the new (15 of 15). The first
  run of a session is the slowest whichever statement it is (control: the order reversed).
- **The three live users** (read-only, before on `3b5359004` and after on the build).
  All three are in `America/Vancouver`. One has two active goals, neither with a target date,
  and 75 tasks, of which one is open (medium priority, not due this week); the other two have no
  goal and no task. On the build `goal_deadlines`, `at_risk_goals` and `this_week_task_uids` are
  empty for all three at both depths, and `task_priorities` holds the one open task at 0.5, the
  number the card's loop took for it already. Every answer read is equal before and after: the
  sidebar dot and its counts, the advancing, stalled and achievable goals, the plan's goals, the
  card's rows and every task it would offer, the future-state prediction, the profile-hub task
  stats, and each goal's risk read, pace verdict and Goals-page group. No live door moves.
- **Tests.** `tests/unit/models/test_goal_pace.py` (the three functions and the Goal's two
  methods), `tests/unit/test_goal_and_task_fields.py` (the populator, each goal test through
  both builds), `tests/unit/services/goals/test_risk_factors_read_the_pace.py` (the two lists,
  eleven states each), the future-state tests in
  `tests/unit/test_askesis_action_recommendation_engine.py`, the card's loop in
  `tests/unit/test_schedule_time_slot.py`, and
  `tests/integration/test_goal_and_task_fields_reach_their_readers.py`: eight learners seeded at
  the real doors, the clock travelled by its timestamp, the zone pinned by the module, each
  field read through both builds, each door through a signed-in client, and the plan through
  the hub's method. On `3b5359004`, 395 unit cases and 28 of the 38 integration tests of the
  first head failed; the ten that passed are the premises and the cases whose answer is the
  default. The premises have tests of their own (each goal is stored as the module says; the
  day is the Wednesday). The card's learner with more tasks than the card keeps has four
  low-priority tasks and three high-priority ones, and the test asks for the three
  high-priority: no statement orders its tasks, and with three low and one high the test
  stood on the order the build happened to list them in.
- **Controls, each failed once on purpose.** Source: 18 mutations at the unit tier
  and 17 against the real graph, each restored after its run, each red: exactly on pace counts
  as behind; the target day counts as passed; a passed date alone is not at risk; no start date
  reads as all time used; a span no day long as none; the Goal compares percents; either build
  writes no goal pace; a goal that is not active is judged; a finished task gets a number; the
  standard build reads no week; the week ends on the Saturday, is the UTC day's, or holds open
  tasks only; the card cuts before it ranks, keeps a finished task, or ranks lowest first;
  "Behind schedule" for active goals only, or from four points behind; "Slow progress rate"
  from the rate; the prediction in its old unit, or split by its own figure. Instrument: with
  the module's zone pin removed under `SKUEL_TIMEZONE=Asia/Tokyo`, with the clock travelled by
  a naive local time, and with the goals read on the seeding day, every test errors at the
  module's own check of the day; with no progress written 14 fail, the goal premise among
  them. Zone: the unit files pass under `SKUEL_TIMEZONE` of `Asia/Tokyo` and
  `Pacific/Kiritimati`, the integration file under `Asia/Tokyo` with its pin. After the review:
  six more at the unit tier and seven against the real graph (exactly on pace counts as
  behind; float rounding alone puts a goal behind; the same figure is a band of a tenth; the
  Goal divides its raw percent, or compares percents; the populator takes the row's progress
  raw; the card's three, and the rich build writing no number, on the reseeded learner). One
  was silent against the real graph on its first run: no seeded goal held a tally's percent.
  The goal two thirds done by a tally was seeded for it, and the control is red.
- **The review** (Codex, one round on the first head, five findings). The strict comparison
  of fractions put a tally exactly on its pace behind: a regression against `3b5359004`,
  fixed as above. The model's verdict divided the raw stored percent, so a percent stored as
  not-a-number read as on track and one stored as text raised: it reads
  `calculate_progress` now, and the populator applies the same rule to its rows. The card's
  integration test stood on listing order and a seed branch compared a raw status word: both
  changed. One finding is left open: the populator reads a stored start or target date with
  `day_named` (a moment is its day in the user's zone) and the node mapper reads a
  moment-shaped date by its digits, so the two would name different days for a date stored as
  a moment near midnight. No door stores a goal date in that shape (read off the graph: ISO
  day strings); which reading is right is the UTC Instants arc's question.
- **Where the census differs.** The row's first wording had one rule read by `assess_goal_risk` and `identify_risk_factors`: the name
  is two functions in two services, and `assess_goal_risk` computes nothing of its own (its
  list is the prediction's). The card's loop was listed as a reader that needed a writer; it
  also cut before it ranked and offered finished tasks, which no writer fixes.

**Lesson:** a field with no writer hides the defects of its reader. The card's loop read a map
that was always empty, so nobody could see that it took three before it ranked, or that the
list it cut held finished tasks: both were invisible while every task scored the same 0.5.
Before writing a field, run its reader on a state the default could not show: more candidates
than the reader keeps, and one the reader should refuse.

**The analytics goal numbers read the goal (between rows 5 and 6, 2026-12-23, #1907).** `main`
was at `d5e342f90`. The sixth of the places row 5 left open.

- **What it did.** `AnalyticsMetricsService.calculate_goal_metrics` read
  `getattr(goal, "progress", 0.0)`. `Goal` has no `progress`, so every goal read 0, and the
  function's own rule (under 30% is at risk) put every goal at risk.
- **What each number is.** The function counts the goals its range read returns and reads each
  one: `avg_progress_percentage` is the mean of `Goal.calculate_progress()` as a percent (a
  stored value that is not a finite number is no progress); `at_risk_count` is
  `pace.goal_at_risk` as of today in the user's zone (behind the share of its time used, or past
  its target date); `on_track_count` is every other goal still pursued. The 30% rule is gone.
  A paused goal is judged like an active one, as the Goals page groups it. A goal set aside
  (archived or failed) is counted and averaged and is in neither group, as
  `Goal.is_set_aside` says of it, so the two can sum to less than the count.
- **Which goals are counted is unchanged, and open.** The range read
  (`GoalsService.get_user_items_in_range`) returns the goals whose target date falls in the
  period and whose status is neither completed nor cancelled, the newest hundred. So a goal
  with no target date is in no period, and "Active Goals" on the page holds paused, draft,
  archived and failed goals. The label is as it was.
- **Where the numbers leave.** The Analytics page's goals view
  (`GET /ui/analytics/view?analytics_domain=goals`: four stat cards and the report's
  markdown), the monthly life review (`GET /api/analytics/monthly-life-review`:
  `goal_progress_analysis`, `monthly_trends.completion_trends.goals` and the summary's "Goal
  progress" sentence; the quarterly and yearly reviews carry the same block), the weekly life
  summary's JSON (`layer_1_activities.goals`, the whole dictionary), and the report file each
  view of the page and the goal-achieved handler save (since #1911 a view saves none). No
  reader computes from the three
  figures: each shows them or passes them on. The weekly life summary's page shows none of
  them, and the cross-domain patterns read the count alone.
- **The seeded learner** (fourteen goals created at the real door forty days before one
  Wednesday, read that Wednesday at noon, `America/Vancouver`):

  | Period | Before | After |
  |---|---|---|
  | every seeded date | Active Goals 11, On Track 0, At Risk 11, Avg Progress 0.0% | 11, 4, 6, 50.2% |
  | the month | 4, 0, 4, 0.0% | 4, 1, 3, 54.2% |

  The eleven are five active goals on or ahead of their pace or behind it, one two thirds
  done by a tally, three due today or past their date (one with no start date), a paused goal
  and an archived one; the goal with no target date, the achieved goal and the cancelled goal
  are not counted. The archived goal is why 4 and 6 sum to 10. A learner whose two active
  goals have no target date reads 0, 0, 0, 0.0% before and after. At 375px the four cards
  stack, the page does not scroll sideways, and each value fits its card.
- **The three live users** (read-only; the old file loaded from git beside the build, in one
  process). One has two active goals, neither with a target date; the other two have none.
  Over the page's five closed periods and one range holding every date, each answer is
  equal before and after: every figure 0. No live door moves. The probe's control: one
  hand-built goal, 60% done at half its time, reads at risk and 0.0% by the old file and on
  track and 60.0% by the build.
- **Tests.** `tests/unit/services/test_analytics_goal_metrics_read_the_goal.py` (44 cases over
  hand-built goals: each percent, a stored progress that is no number, 22 states of the rule,
  one goal of each kind, the zone's day) and
  `tests/integration/test_analytics_goal_metrics_read_the_goal.py` (three learners at the real
  doors, the clock travelled by its timestamp, the zone pinned by the module; the page, its
  markdown and the monthly review). On `d5e342f90`, 29 of the first 42 unit cases and 4 of the
  8 integration tests failed; the ones that passed are the premises and the states whose
  answer is the old default. One assertion in `tests/unit/test_weekly_life_summary_composition.py`
  held the old answer (`on_track == 0` for an active goal with no target date) and now holds 1.
- **Controls, each failed once on purpose.** Source, ten at the unit tier and seven against
  the real graph, each restored after its run, each red: the absent attribute is read again;
  under 30% is at risk; the verdict is `is_on_track()` alone, so a passed date is not at risk;
  a goal set aside is judged; a paused goal is set aside; the stored percent is averaged raw;
  the average leaves as a fraction; the average is over the goals still pursued; today is the
  UTC day; the target day counts as passed. Instrument: the unit stub hands back the finished
  goals, or seeds every goal with no dates; the integration module writes no progress, reads
  the goals on the seeding day, travels the clock by an aware local time, or runs unpinned
  under `SKUEL_TIMEZONE=Asia/Tokyo`: each red. Zone: the unit file passes under `Asia/Tokyo`,
  `Pacific/Kiritimati` and `Pacific/Pago_Pago`, the integration file under `Asia/Tokyo` with
  its pin.
- **The sibling functions of the file** were read by shape (every `getattr` with a default,
  every key read with a default) and run on a learner seeded at the real doors. Two more read
  a name their input does not carry, and each needs a decision about what its number means,
  so neither is changed: `calculate_choice_metrics` reads `quality_score` and `reviewed`,
  which `Choice` does not have (a decided choice with an outcome and a satisfaction of 5 reads
  "Reviewed 0"); `calculate_journal_metrics` reads `action_items` from a metadata map that
  holds a title, a summary and themes. Filed with them: an event created from 09:00 to 10:00
  reads "Hours Scheduled 0.0", and three docstrings say dates are ignored where the read
  ranges on one (habits on the day they were created, principles on their adoption date,
  choices on their decision deadline).

**Lesson:** a figure that is the same for every input is a missing read, and the place to see
it is the door with two unlike inputs. Every goal read "at risk" and 0.0%; one learner with a
goal ahead of its pace and a goal behind it shows it at once. A census by shape (a default
beside a name) then finds the rest in the same file.

## Row 6, measured (2026-12-23, #1908)

`main` was at `036f3e0c5`.

- **The type probe, for the four at once:** 11 errors in five files: the eight production reads
  the census counted and three writes in tests. No write in production, and a scan of the
  tracked Python for the four names as string constants found none. A control,
  `pending_choice_uids` stripped beside the four, showed 18 lines of its own. One read looks for
  `completed_event_uids` by a computed name (`_is_completed` on the relationship service,
  staged, no caller).
- **The class holds 147 fields** (`completed_event_uids` is the new one). The `# STAGED:` marks
  cover the same 47. Of the comments row 0 marked "Nothing writes", one remains, on
  `recently_mastered_uids`.
- **The rule and the carrier, per field.**

  | Field | Rule | Carrier | Depth |
  |---|---|---|---|
  | `completed_event_uids` (new, a set) | every event the user owns whose status is completed, whatever its date | one small row per owned event (`EventStandingRow`: uid, day, status, recurrence pattern), read by `populate_event_standing` | both |
  | `missed_event_uids` | dated in the seven days before today, in the user's zone (`today − 7 ≤ event_date < today`), and neither completed nor cancelled; scheduled, active and no status all count; an event dated today is not missed until tomorrow | the same row and method; the verdict is `core/models/event/standing.py::event_missed` | both |
  | `recurring_event_uids` | the events `upcoming_event_uids` holds that repeat, in its order; an event repeats when its `recurrence_pattern` is set and is not `none` (`event_repeats`) | the same row and method | both |
  | `resolved_choice_uids` | every choice the user owns that is decided (`Choice.is_decided()`: a decision recorded, or the status completed), with no window | one `collect` under `build_choice_decided_predicate` beside the pending one, in each build's read of the user's choices | both |
  | `decisions_aligned_with_principles` | how many of the user's choices, decided or not, at least one principle they own informs, whatever that principle's status | the key the rich build already read, `choices_principle_informed`; no statement change | rich |

  A unit table names every member of `RecurrencePattern` and every status an Event can hold, so
  a member added later fails it. An instance the staged creator of recurring instances would
  make carries a parent and no pattern, and is not counted. `decisions_aligned_with_principles`
  counts choices, and it and `decisions_against_principles` do not split the choices between
  them: one choice can be informed by one principle and dishonour another, and most are neither.
  The field's comment says so. `decisions_against_principles` is row 6b's and is not written.
- **One rule for "missed", and who reads it.** `core/models/event/standing.py`, beside the Event
  model: `event_passed_unattended` (dated before today, neither completed nor cancelled) and
  `event_missed` (the same, inside the seven days). Its readers are the populator (the field),
  and `EventsProgressService.get_attendance_rate` and `get_weekly_summary`, which read
  `event_passed_unattended` over their own periods. Their answers on the seeded learner are what
  they were before: missed 7 over 7 days, missed 8 and 15.4% over 30, and 4 and 4 for the two
  weeks.
- **The same ideas computed elsewhere, left as they were.** The event card and the detail page
  print a past date in red for any event not completed, a cancelled one included, with no
  seven-day edge (10 red on the seed against 7 missed). `EventsBackend.get_recurring_events`
  answers every event with a pattern stored, `none` and past ones included (7 against 5). The
  detail page shows "Recurrence: Pattern none" for an event stored with `none`, which the create
  form offers beside a blank. The progress report's `events_attended` is the completed events
  dated inside the report's period: run on the seed by a direct call to
  `ProgressReportGenerator._completions_from_context`, it is 2 for seven days and 2 for thirty,
  where the field holds 4 (two completed events are dated after today and one 35 days back).
  The events dual-track's attendance rate (14%, 3 of 22, future and cancelled events in its
  denominator) and `get_attendance_rate(30)` (15.4%, 2 of 13) are two rates. The engagement's
  closure counts an archived undecided choice as done; the synergy ratio now counts it on
  neither side.
- **Each reader, before and after** (the seeded learners, the clock travelled to a Wednesday
  noon, `America/Vancouver`):

  | Door | Depth | Before | After |
  |---|---|---|---|
  | The sidebar's Choices badge (`GET /api/sidebar/badges`, every Tasks+ page) | rich | `8/8`: the total was the pending alone | `8/13`; a learner with one pending and one decided reads `1/2`. The dot is unchanged (it reads the pending) |
  | The sidebar's Events dot | rich | green | yellow for a learner with a missed event (seven missed, and one). Never red: the rule's first argument is a constant 0. The badge text is unchanged (`4/12`) |
  | The sidebar's Principles dot | rich | green on (0, 0) | green on (6, 0): no change until `decisions_against_principles` has a writer |
  | The Insights card "Am I living toward my life path?" (`GET /insights/hub/alignment`) | rich | Principles 47%, overall 12% | Principles 67%, overall 15%, still "drifting". The first part of the Principles figure is aligned over aligned plus against, and against is 0 until row 6b: **it reads 1.0 for any learner with one informed choice** |
  | The Insights card "What helps many things at once?" (`GET /insights/hub/synergies`) | rich | an engaged step with one pending and one decided spawned choice: 30%, "0/1 completable spawned items complete (0%)" | 60%, "1/2 completable spawned items complete (50%)" |
  | `GET /api/context/dashboard` (no page or script calls it) | rich | `recurring_count` 0, `missed_count` 0 | 5 and 7 |
  | The profile hub's stats (`get_profile_hub_data`, which no route reaches) | standard | attended 0, choices pending 0 and resolved 0, each a constant | attended 4 (the count of `completed_event_uids`), pending 8, resolved 5 (the two lists' lengths) |
  | `_is_completed` for an event (staged, no caller) | either | no event read as completed through the context | a completed event's uid is found there (a direct test, with a stand-in whose own status is stale) |

  No door reads any of the five at standard depth except the profile hub.
- **The three live users** (read-only, both depths built before and after). One owns five
  events, all scheduled and dated in July, and eight choices, all with the status completed and
  none informed by a principle; the other two own no event and no choice. `resolved_choice_uids`
  goes from empty to eight for the first, at both depths; every other field of the five is empty
  or 0 for all three, and the three lists that must not move (`upcoming_event_uids`,
  `today_event_uids`, `pending_choice_uids`) are equal in order. So one live door moves: **that
  learner's sidebar Choices badge reads `8` where it read `0`.**
- **The statements.** The standard statement and two of the rich build's ten carry the new
  keys; no statement is added and no `MATCH` clause is.

  | Statement | Characters before | After | What changed |
  |---|---|---|---|
  | `CONSOLIDATED_QUERY` | 9,419 | 10,002 | the events match and the choices match lose their `WHERE`; the lists they fed become `CASE` collects with the same members, beside the event rows and the decided list |
  | `habits_and_events` | 11,489 | 11,332 | the events match loses its window `WHERE`; the two uid lists and the rich rows keep the window in their `CASE`, and the event rows are collected from every owned event. A nine-line comment on habit prerequisites moves from the statement's text to a comment above it |
  | `principles_and_choices` | 11,662 | 11,799 | the choices match loses its `WHERE`; the pending list is as it was, the decided list is collected beside it, and the rich rows keep to the pending and the window's. Four ruled lines of its banners are gone |
  | the rich registry | 10 statements, 60,653 | 10 statements, 60,633 | the largest is still `tasks_and_goals`, 12,309 |

  Every key the old statements returned is equal in the new ones, lists in their order, for the
  four seeded learners and the three live users (old text and new run with the same parameters:
  22 columns of `CONSOLIDATED_QUERY`, six keys of `habits_and_events`, four of
  `principles_and_choices`). The plan-cache guard passes on each. On the live graph the
  standard build's wall time is unchanged (medians of six, old source then new: 1,561.5 and
  1,591 ms, 1,545.5 and 1,530.5, 1,558.5 and 1,574.5).
- **Why the rich keys ride on two existing statements: a slow mode of the rich build, measured
  in this row, its cause found after it (the next entry).** From the laptop to the live graph (a round trip is about 300 ms) a rich
  build takes about 0.6 s, or about 1.4 s: in the slow mode one of its sixteen concurrent
  reads comes back two to three round trips late, while the server reports 0 to 2 ms for it.
  All figures are builds in the slow mode (1 s to 2 s) for one learner who owns nothing, old
  source against a variant, shuffled in one process.
  - *A seventeenth read.* This row was first built with its own registry entry. 20 of 40
    builds were slow against 2 of 40 for old source (medians 1,239 and 615 ms), and for
    another learner 26 of 30 against 20 of 30. Replaying the build's reads through plain
    sessions, 24 times each: 15 reads never, the 16 of old source 3, 17 reads 8; 16 reads and
    one `RETURN 1`, 8 of 14; 20 reads, 13 of 14; 12 and 14 reads never; 24 reads of `RETURN 1`
    alone never.
  - *Sixteen reads, the decided list as one more key of `principle_choice_outcomes`.* 26 of 40
    against 13, 28 against 12, and, with the registry's texts cut to no more characters in all
    than old source's, 21 against 8. With only that statement changed (25 each): 11 against 3, 11 against 2, 11
    against 5; in its `rich` map and not a `uids` map, 12 against 5. The old text of that
    statement with a comment added to the same length: 1 against 2. With only
    `habits_and_events` changed: 1 against 3.
  - *Sixteen reads, as built.* 22 against 17 and 13 against 18 (two runs in minutes that were
    slow for both: medians 1,676 and 1,647.5 ms, 1,059 and 1,355.5), then 14 against 6 and 3
    against 10 (medians 620 and 615, 614.5 and 629.5). Over the four runs, 52 of 160 against
    51 of 160; builds of 2 s and more, 19 against 26.
  - *One more figure that fits neither:* old source with `habits_and_events` and
    `principle_choice_outcomes` both padded by comments (538 and 181 characters), 20 of 30
    against 6 of 30.

  So the slow mode is there on old source, it grows with a seventeenth read, and at sixteen it
  grew when one small statement returned one more key but not when two large ones did. It did
  not follow which registry the build before used. Not seen in slow builds: a stall of the
  event loop (the longest gap was 15 ms), or a connection opened or closed; the kernel's count
  of retransmitted segments rose by 6 over 34 builds. A build of 2 s and more is another
  thing: in each one looked at, the driver refreshed its routing table, closed a connection
  and opened one (about 1.9 s). The mechanism was not looked for further in this row.
- **The rich build's latency has three causes (measured on `43dbffbac`, after this row; #1909
  removes the second and #1910 the third).** Every figure is from one laptop about 300 ms from the live graph;
  walls are medians in ms, variants shuffled in one process.
  - *The slow mode is a segment lost on the measuring laptop's link.* The last segment of the
    burst of sixteen replies is lost on its way in, and the server sends it again 0.75 to
    0.93 s later: the client retransmits nothing, the late socket counts out-of-order
    arrivals, and the late read is the last one sent in 24 of 31 cases. With the laptop kept
    sending on its link (a trickle of datagrams to its gateway), builds with a late read are
    13 of 195 against 100 of 195 as built; the same datagrams sent to the laptop itself change
    nothing (17 of 40). Three more `RETURN 1` in the burst make 19 of 20 builds late, and none
    of 20 with the trickle. Ten of the trickle's 13 came in two runs (4 of 20, 6 of 15), and
    the rate as built moved between 30% and 100% over one afternoon with nothing changed,
    which is the drift this row's own runs show. Two requests longer by comments (538 and 181
    characters, today's source) change nothing: 8 of 30 against 7 of 30. Not run again: the
    one more key of `principle_choice_outcomes`, and the padded figure on old source. Nothing
    in the repository causes the loss and nothing in it removes it.
  - *A build after ten quiet seconds opens a connection.* The live instance's routing table
    lives ten seconds. A session that names no database has the driver refresh it from the
    address it was built with: name resolution, a new TLS connection, a sign-in, the route
    request, and that connection closed again, 1.5 to 2.0 s before the first read goes. With
    #1909 the app's sessions name the database the server reports at connect, and the refresh
    is one round trip on a connection the pool keeps. The built tree against itself with the
    name taken away, two drivers in one process, an 11 s pause between builds, the link kept
    awake, four runs of seven: 2,357 → 828, 2,366 → 798, 2,355 → 809, 2,360 → 801. In each
    run the named driver opened one connection, at its first refresh (2,371 to 2,424 ms), and
    kept it.
    Before it was built, with the name given by hand: 2,345 → 794 and 2,356 → 813 (11 s,
    awake); with the link as it is, 3,855 → 1,868 (11 s), 3,844 → 1,984.5 (30 s) and
    3,590 → 1,508 (3 s); back to back 520 and 522, the unnamed driver's three refreshes at
    2,289 to 2,322 and the named one's at 765 to 794.
  - *The replies carry no vector (#1910).* A statement returns each node whole as every
    property but its vector (`n {.*, embedding: null}`). An embedded entity's vector is 9,219
    bytes on the wire, and the one account that owns embedded entities owns eleven: a build
    brings it 47,860 bytes, where returning the vectors brought 177,134 (fourteen of them,
    129,066 bytes: a learning path and two steps are returned twice). The other two accounts'
    builds bring 20,867 and 20,574 bytes either way. Each statement sent alone answers in one
    round trip, the largest too: the cost was size on the wire, more flights for a reply and
    more segments to lose. The measurements are in the entry "The rich replies hold no
    vector", below.

  What remains after #1909 and #1910: the route request after ten quiet seconds (one round
  trip, about 0.27 s here) and the lost segment on the measuring laptop's link. Not measured:
  the app's own server process, a signed-in page, several requests of one page waiting on one
  refresh, and any path but this laptop's.
- **Tests.** `tests/unit/models/test_event_standing.py` (49 cases: every recurrence pattern,
  every status, the window's edges at 8, 7 and 1 days back and today),
  `tests/unit/test_event_and_choice_fields.py` (26 cases: the populator through both builds,
  an event whose day cannot be read, the one decided predicate and the one event row in both
  builds' statements with no `WHERE` before them, no token left unreplaced, the numerator, the
  profile hub's counts) and
  `tests/integration/test_event_and_choice_fields_reach_their_readers.py` (38 tests: four
  learners seeded at the real doors forty days before a Wednesday and read at its noon; each
  field at both depths; the day at noon, at 23:30 and half an hour into Thursday; the three kept
  lists against the old statements' texts; then each door of the table above). On `036f3e0c5`,
  26 of the 38 and 19 of the first 25 unit cases failed; the ones that passed are the premises.
  `tests/integration/test_rich_context_statement_equivalence.py` holds the rows of an event
  sixty days old and the rich rows that leave it out.
- **Controls, each failed once on purpose.** Source, nineteen, each restored after its run,
  each red: the window is eight days; `none` repeats; today counts as passed; a cancelled event
  counts; recurring is read from every row; either build skips the event rows; the aligned
  count is not written; decided is `decided_at` alone; the standard upcoming list loses its date
  test (silent at the unit tier, red against the real graph); the standard pending list, or the
  rich one, loses its predicate; attended stays 0; the rich events match, or the rich choices
  match, is cut to the window again; the rich event rows, or the rich choice rows, are no
  longer kept to the window (red in the equivalence file alone); today's rich events lose their
  window and their open test; the rich decided list is the pending. Instrument: a wrong
  expectation in the unit table, and a wrong `MISSED` set with a wrong reference statement in
  the integration module, each red. Zone: the unit files and the integration module pass under
  `SKUEL_TIMEZONE=Asia/Tokyo`.
- **The review.** Codex reads each head; its verdict on each, and the answer to each finding,
  are on the pull request.
- **Where the census differs.** The plan for this row said an eleventh registry statement would
  add no wall time to the rich build, because the build gathers its reads. On a container and
  by each statement's own timing that is true; on the path a person is on it was false, and
  two carriers were built and measured before the third.

**Lesson:** a statement measured alone says nothing about the build it joins. Each of this
row's statements took 300 ms alone, old or new, and the server's own time for each was 3 ms;
the cost was in the build of sixteen, and only on the live path. Time a change to a concurrent
read as the whole build, against old source in the same process and the same minute, in a
shuffled order, and keep the control that changes the text and not what it reads.

**The rich replies hold no vector (between rows 6 and 7, 2026-12-23, #1910).** `main` was at
`57c4c547f`. The third of the three causes above.

- **What it does.** Nine places in five of the registry's ten statements return a node whole,
  one for each kind `read_rich_context_nodes` reads (task, goal, habit, event, principle,
  choice, Ku, learning path, path step). Each returned `properties(n)`; each returns
  `n {.*, embedding: null}`. No statement is added, no `MATCH`, no key of any reply.
- **Nothing reads the vector.** Each of the nine maps has one reader, `_read_items` in
  `adapters/persistence/neo4j/rich_context_reader.py`: it reads `title` and `uid` by name and
  hands the map to `from_neo4j_node`, which reads one stored value for each field of the model
  and nothing else. None of the nine models declares a field named `embedding`, and no class
  under `Entity` declares one whose name holds "embed" or "vector"; `embedding` is registered
  node state on all nine (`EMBEDDING_OWNED_PROPERTIES`), written by
  `EmbeddingsBackend.store_embedding_metadata` alone. `core/` receives the models, never a
  map. It is the one vector property that writer stores, and a walk of the three live users'
  replies finds a float list under no other key; chunks hold their own vectors, and no
  user-context statement returns a chunk.
- **Present with no value, or absent.** Cypher's manual does not state what a projection
  holds when `.*` and a literal entry name the same key, and names no function that returns a
  map without a key. Measured, on the live server for embedded nodes and on the integration
  container for nodes with a vector and without: the literal wins, so each map holds
  `embedding` with no value (`StoredValueCensusBackend` already reads by the same spelling). The
  reader builds the same model from a map without the key, a map holding it with no value and
  a map holding 1,024 floats (a unit test over twelve maps). One log line can differ: the
  ERROR for a node with no uid lists the map's keys, and lists `embedding` for every such
  node.
- **The census by shape.** Beside the nine, no statement the rich build sends returns a node
  whole: the six reads beside the registry return named properties, and so does the standard
  build's `CONSOLIDATED_QUERY` (their text read for `properties(`, a `{.*` projection, a node as a map value, in a
  `collect` or bare in a `RETURN`; the nodes collected inside the registry's statements are
  unwound or reduced to uids before the `RETURN`). Walked on the driver's records for the
  three live users: no graph object and no float list in any of the sixteen replies. The
  build's seventeenth statement, the read of the `:User` node before the sixteen, returns
  that node whole (1,350 bytes; none of the three holds a vector).
- **Where the earlier figures were short.** The investigation counted thirteen vectors and
  119,847 bytes. There are fourteen: the principles statement returns one, and its reply
  (15,984 bytes) was under the size that tool broke down.
- **The bytes, per live user** (one rich build, seventeen statements, read on the sockets):

  | Account | Vectors returned | Before | After | The control |
  |---|---|---|---|---|
  | owns eleven embedded entities | 14 | 177,134 | 47,860 | 176,814 |
  | owns none | 0 | 20,867 | 20,867 | |
  | owns none | 0 | 20,574 | 20,574 | |

  The control is the same respelling with a small unread key overridden in place of the
  vector (`embedding_model`): the bytes barely move, and neither does the wall below. By
  statement, for the first account, each sent alone: `tasks_and_goals` 33,879 → 6,159,
  `habits_and_events` 42,657 → 5,719, `principles_and_choices` 15,984 → 6,744, `curriculum`
  66,706 → 11,308; the other six are as they were. Every node map is equal to the old one key
  by key, the vector aside, and so is everything beside the maps.
- **The wall, every run** (medians of ten in ms, old registry against the build against the
  control, shuffled in one process; "awake" is the run with the link kept awake):

  | Account | Run | Before | After | Control | Before, awake | After, awake | Control, awake |
  |---|---|---|---|---|---|---|---|
  | eleven embedded | 1 | 3,594.5 | 2,378.5 | 3,063 | 1,510 | 766 | 1,499 |
  | | 2 | 3,780.5 | 2,422.5 | 3,603.5 | 1,758 | 752 | 1,640 |
  | | 3 | 3,356 | 2,440.5 | 3,596 | 1,503.5 | 750.5 | 1,696.5 |
  | none | 1 | 1,416.5 | 1,380 | | 526 | 522 | |
  | | 2 | 1,024 | 1,478.5 | | 514.5 | 518 | |
  | | 3 | 1,340 | 683.5 | | 517 | 523 | |
  | none | 1 | 1,504 | 1,087 | | 519 | 519 | |
  | | 2 | 704 | 1,511.5 | | 523.5 | 520.5 | |
  | | 3 | 1,487 | 1,420.5 | | 518.5 | 521 | |

  For the two accounts whose replies are the same bytes, the build with the link awake is
  the same within 6 ms in every run. With the link as it is their medians go both ways (the
  build is slower in two of the six runs and faster in four): that is the lost segment, in
  36 of 60 builds before and 37 of 60 after.
- **The statements.**

  | Statement | Characters before | After |
  |---|---|---|
  | `tasks_and_goals` | 12,309 | 12,327 |
  | `habits_and_events` | 11,332 | 11,352 |
  | `principles_and_choices` | 11,799 | 11,819 |
  | `knowledge` | 4,730 | 4,740 |
  | `curriculum` | 10,127 | 10,147 |
  | the registry | 10 statements, 60,633 | 10 statements, 60,721 |

  Ten characters a place; a comment inside `tasks_and_goals` that named `properties(goal)`
  is two shorter. The plan-cache guard passes on each of the fourteen statements it runs. On
  the live server each registry statement, old text and new, answers in 0 to 3 ms from its
  second back-to-back run on.
- **The built context.** Built from the old registry and from the new in one process with the
  clock held, the three live users' contexts are equal in each of the 147 fields (57, 22 and
  19 of them hold a value); so are the three seeded learners' below.
- **Tests.** `tests/integration/test_rich_context_replies_hold_no_vector.py` (ten tests; three
  learners seeded at the real doors: the six Activities at their create routes, a Ku, a step
  and a path by the content-vault door, one given a vector on each of its nine nodes by the
  embedding writer, one given none, one owning nothing): no reply holds a float list; each
  returned node is its whole map but for the vector, against the same statements returning
  `properties(n)`; the built context equals the one those statements build, field by field.
  `tests/unit/test_rich_context_statement_merge.py` gains the guard: every node a `*_QUERY`
  statement of the module returns whole is a `{.*, embedding: null}` projection, and there are
  nine. `tests/unit/adapters/test_rich_context_reader.py` gains the three-shapes test. On
  `57c4c547f`, 4 of the 10 integration tests and the guard failed; the ones that passed are
  the premises. The 39 integration modules that name the rich build, its statements or its
  executor pass, one at a time.
- **Controls, each failed once on purpose.** Source, each restored after its run and compared
  byte for byte: each of the nine places returning `properties(n)` again, one at a time (the
  guard red nine times, and `test_no_reply_holds_a_vector` red nine times against the real
  graph); a place that overrides a small unread key and keeps the vector; a place that leaves
  out a read key beside the vector (the choice's description: the guard, the whole-map
  comparison and the built context each red; a Ku's title: the built context red); a tenth
  node returned whole. Instrument: the guard's shape matching nothing; the fixture storing no
  vector; the whole-map statements being the registry's own; the float-list walk finding
  nothing; the plain learner expected to hold vectors; the reader test's keyed maps losing
  their titles, or expecting one refused node: each red. One control stayed green at first,
  and the fault was the instrument's: the whole-map twin was derived by a pattern that knew
  only the vector's override, so a place that left out a second key had no twin to differ
  from in the built-context test. The twin now puts back any projection, and that control is
  red. One observation, expected green: with the no-vector assertion changed to require the
  key, every returned map holds `embedding`.
- **Left as they are, with their bytes.** Each embedded node also returns the embedding
  writer's four stamps, which no field reads (`embedding_text_hash`, `embedding_updated_at`,
  `embedding_model`, `embedding_version`: 209 bytes a node), and a grounded task three more
  (156 bytes): about 3 KB of the first account's 47,860. Overriding them is four to seven more
  entries at each of nine places, about 100 more characters a place and 276 in the largest
  statement, for 6% of the reply. The curriculum statement returns each enrolled path and each
  step in progress twice (`entities` and `rich`), and the reader builds the `entities` lists
  from the `rich` models: about 3,470 of that reply's 11,308 bytes for the first account.
  Both are filed. So is the count beyond the user context: 108 statement texts in 30 files
  under `adapters/persistence/neo4j/` return a node whole (a count by shape over string
  literals, the generic backend's reads among them), and one that returns an embedded entity
  returns its vector to a mapper that reads no such field.

**Lesson:** a tool that breaks down only the large replies reports a floor: the fourteenth
vector sat in a reply under its threshold, and the count was repeated as a total. Walk every
reply for the shape, then print the largest.

**An Analytics page view writes no report file (between rows 6 and 7, 2026-12-23, #1911).**
`main` was at `85b54cfbc`. Mike's ruling of the same day: a page view writes nothing; a report
is saved when the learner asks for one.

- **What it did.** `AnalyticsService.generate_report` ended by handing its report to
  `_save_report`, which writes `{report_dir}/{domain}/{first day of the period}_{report uid}.md`
  (`report_dir` is `data/reports/` unless the constructor is given another, and the composed
  app gives none). The Analytics page's view door (`GET /ui/analytics/view`) calls
  `generate_report` for a custom range and one of its three period wrappers for the five closed
  periods, so each press of **Generate Analytics** left one file.
- **What it does.** `generate_report` computes the report and returns it. `_save_report` is the
  one writer of an analytics report file, and its callers are the three milestone handlers, each of which
  saves the report it generates: their files are as they were (below). The view door is
  unchanged in what it answers. No context field is touched.
- **The census.** Callers of `generate_report` and its wrappers in production code: the view
  door (six call sites, one per period) and the three handlers in the same class
  (`handle_goal_achieved`, `handle_learning_path_completed`, `handle_habit_streak_milestone`,
  subscribed in `services_bootstrap/_event_wiring.py`). No other route, no script, and neither
  the progress report nor Askesis calls one (the progress report reads the cross-domain
  patterns and the life-path alignment). Readers of a saved file: none. No route serves one,
  no service or script opens one, and no doc tells a person to. The one other writer under
  `data/reports/` is the teacher's feedback file (`adapters/inbound/teaching_api.py`,
  `{teacher uid}/{entry uid}/feedback-<token>.md`), which its own download door serves and
  which this change does not touch.
- **No door asks.** The page has the two pickers, **Generate Analytics**, and **View as
  Markdown**, which shows the report's markdown on the page. Nothing on it saves or downloads,
  and no API route does. So the ruling's second half has no door to wire, and none is built
  here. Ruled the same day and built in #1915: the card's download link
  ([§ Analytics: a report is downloaded, a milestone saves none, measured](#analytics-a-report-is-downloaded-a-milestone-saves-none-measured-2026-12-24-1915)).
- **The three handlers are not page views, and are as they were.** A goal achieved saves a
  goals report, a learning path completed a tasks report (no `AnalyticsDomain` member names
  learning), a habit streak of 7, 30, 100 or 365 days a habits report, each for the thirty
  days to today. A handler does nothing else: it logs, generates and saves. Ruled the same
  day and built in #1915: they generate and save nothing (the same section).
- **The files on this laptop** (read, none changed): 11,075 under `data/reports/`, 44 MB:
  `goals/` 7,994, `tasks/` 2,002, `habits/` 1,078, and one teacher feedback file. A saved
  report's path names no user. The habit reports list each habit by title, and all fourteen
  titles that appear in the 1,078 are test seeds (`ha2…`, the seeds of
  `tests/integration/test_habit_success_rate_hydrated.py`, and titles carrying a `zzz` mark):
  the bootstrapped app the integration tier runs is composed with the default directory, so
  that tier's milestones save into the working tree's `data/reports/` (gitignored). `goals/`
  took 364 files on 2026-12-21 alone. The count is the same before and after this change's
  own runs: its tests give the service a directory of their own.
- **Tests.** `tests/unit/services/test_analytics_report_file_writers.py` (23 cases over a
  service whose six domain reads find nothing: `generate_report` and each period wrapper, for
  each of the six domains, leave the directory empty, and the writer called by hand then puts
  its file in that same directory; a report that fails writes nothing; each handler saves one
  file in its domain's folder, four streak lengths among them; a streak of 15 days and a
  handler whose report fails save nothing) and
  `tests/integration/test_analytics_view_writes_no_file.py` (one learner with a task, a habit
  and a goal made at the real create doors; the real route for each of the 36 pairs of domain
  and period leaves the composed service's directory empty; the tasks view counts the seeded
  task; the goal achieved at the status door saves one file under `goals/`, and six views
  after it add none). On `85b54cfbc`, in a detached worktree, 12 of the 23 unit cases and all
  3 integration tests fail; the 11 that pass are the handlers' cases, which hold what is kept.
- **Controls, each failed once on purpose,** each file restored after its run and compared
  byte for byte. Source: the report saved again inside `generate_report` (12 unit cases and
  all 3 integration tests red); each handler saving nothing, one at a time (1, 1 and 4 unit
  cases red; the goal handler's also red against the real graph); every streak length saving;
  the writer naming another folder (18 unit cases and the achieved-goal test red). Instrument:
  the unit service given another directory than the one read (all 23 red, at the premise);
  its reads failing (18 red); the composed service given another directory than the one read
  (3 errors, at the premise); the view asked for a domain that does not exist (3 red); the
  goal paused where it is achieved (1 red). None stayed green.
- **Filed, not built.** The integration tier's default report directory (above). The
  `AnalyticsService` constructor makes `data/reports/` when it is given no directory, as
  three unit tests of the knowledge-health facade build it. `tests/integration/test_analytics_generation_flow.py`
  builds the service with no domain reads, so each of its handler calls generates nothing and
  saves nothing, and each of its 15 tests ends in `assert True`. A handler's log line says
  "saved to" whether or not the write succeeded, since the writer logs a failed write and
  does not raise.

**Lesson:** a test that says "no file was written" is only as good as its directory. Read the
directory the service holds, not the one the test made, and then make the writer write there
once: the same test that proves the view saves nothing proves the place it looked is where a
file would be.

**What "in the period" means on the Analytics page (between rows 6 and 7, 2026-12-23, #1912).**
`main` was at `beb14e531`. Mike's words of the same day, to "what should 'in the period'
mean":

> "in the period" would show someting that has started and does not have an end date ie it is
> "ongoing." For example, for something ongoing the start date is relevant, the end date isn't.
> "in the period" doesn't show something something that is undated. ie doesn't have any meaning
> for somethign undated.

and, on a choice's "Reviewed": "Reviewed means a choice has had attention paid to it on a
certain date. For example, on December 23, 2026 a choice was reviewed, a review includes notes
added to the choice, ie notes associated to the choice in the form of a log."

- **The rule** is stated once, in the docstring of `core/services/analytics/period.py`, and
  the six metric functions call its one function, `standing_in_period`, each naming its type's
  dates at the call: a thing has a life, and it is in a period when its life overlaps the
  period.
- **Two things are Mike's:** an ongoing thing (started, no end date) is in the period, by its
  start; an undated thing is in no period. **The rest are the arc's readings of his words,
  which he confirmed on 2026-12-23** ([§ The rulings](#the-rulings)), and each is one line of
  that function or one argument at a call:
  1. *A thing with an end date and no start* (a task with only a due date, a goal with only a
     target date) begins at that date.
  2. *The planned end does not end a life.* A task past its due date and still open, a goal
     past its target and still pursued, is in every period from its beginning on (the
     carried-forward case, confirmed by name on 2026-12-23). The line that holds it is
     `last_day` in `standing_in_period`, which does not take `planned_end`;
     `TestThePlannedEndDoesNotEndALife` is the test that turns red without it.
  3. *A finished thing* is in the periods its life overlapped, up to the one it was finished
     in, and every figure that counts finishing (Completed, the completion rate, the average
     completion time, the decision quality) counts it only in the period its finishing day
     falls in: `completion_date`, `achieved_date`, `decided_at` else `completed_at`. Finished
     with no such day on record, it is read at its planned end; with neither, nowhere. The
     same holds for beginning: a figure about what began (habits started, principles adopted)
     counts a thing only in the period its life begins in.
  4. *In play* is `not status.is_terminal()`: a paused or a draft thing is in the period. A
     thing set aside without being finished (cancelled, archived, failed) is in no period.
     Status is read as of now.
  5. *A habit, a principle and a choice begin the day they were made,* by the models' own
     fallbacks (`inception_day` for a habit's `started_at`, a principle's `adopted_date` else
     its made day): none has a start a learner sets in the app. `created_at` is never the
     start of a task or a goal, or nothing would be undated.
  6. *An event is a point:* in the period its `event_date` falls in, whatever its status.
  7. *"Active"* on a tile counts what the context's active list counts, by the model's own
     property (`Goal.is_active`, `Habit.is_active`): a paused goal is paced and averaged and is
     not under Active Goals. `Principle` has no such property, and the Principles list groups
     a paused principle under Active, so for principles Active equals Total: every principle
     in the period is in play. Filed, not built: a `Principle.is_active`.
- **What it did.** Each function made its facade's dated range read
  (`get_user_items_in_range`), a page of 100, on one date per type: a task's `due_date`, a
  habit's `created_at`, a goal's `target_date`, a choice's `decision_deadline`, a principle's
  `adopted_date`. So an ongoing goal, a task with only a scheduled date, a choice with no
  deadline and a principle made in the app were in no period, ever; a habit only in the period
  it was made in; a task or goal finished early or late was "completed" in the period of its
  planned date; a cancelled task and an archived goal were counted; the 101st of anything was
  not. `decision_quality_avg` and the "Reviewed" tile read two names `Choice` does not have and
  showed 0.0 and 0 for every user. "Hours Scheduled" read `duration_minutes`, which no door
  stores, and showed 0.0.
- **What it does.** Each function reads everything the user owns of its type
  (`get_user_tasks` … `get_user_principles`, the whole-set reads) and keeps the things in the
  period. Decision quality is the mean of `Choice.get_decision_quality_score()` over the
  choices decided in the period (`Choice.is_decided`), and with none decided there is no
  number: the report shows "—". The "Reviewed" tile, its report line and its key are gone, and
  nothing replaces them: `Choice` holds no review log, and a figure waits for one (built in
  #1921: [§ The choice review log, measured](#the-choice-review-log-measured-2026-12-24-1921)). An event
  with no stored duration adds the minutes from its start to its end. No context field is
  touched: 147 fields, 47 `# STAGED:` marks.
- **Three counts of what happened.** The yearly review (`GET /api/analytics/yearly-review`)
  names four achievements, and three of them read counts that were "made in the year" under
  the range reads and are "in the year" under the rule: a habit begun in 2025 would be
  "established" again in every later year, and an open choice would be a "key decision".
  The habit dict has `started_count` and the principle dict `adopted_count` (the ones whose
  life begins in the period), the choice dict `decided_count` (the choices the quality mean
  is over), and the three achievement lines read those. The view's markdown report prints
  every key, so it shows the three as lines, and the principles table as a row.
- **An instant no local day can hold is a date not set.** The six functions read every
  instant through `period.local_day`, which answers no day for one that falls outside the
  calendar in the learner's zone (a choice's `decision_deadline` or `completed_at` at the
  first instant of year 1, which the choice update request accepts, in a zone west of UTC). The
  thing is placed as it would be with that date not set, and the learner's other things are
  counted; converted bare, one such instant raised and failed the whole view. A habit's
  start is the model's own `inception_day`, shared with every adherence read, and is not
  guarded here.
- **Where the same dicts go, unchanged in shape:** the view door, the report's markdown,
  `/api/analytics/weekly-life-summary`, the monthly, quarterly and yearly reviews, the
  cross-domain patterns, and the three milestone handlers' files.
- **The census.** `get_user_items_in_range` had six production callers in the metrics service
  and has none there now (`tests/unit/services/test_whole_set_read.py` holds that). Its other
  callers are untouched and still read a page of 100 through it: the calendar, the Today
  ribbon, the visualization aggregation service and the calendar optimization. With the metric's
  call gone, the Principles range read had no caller (its facade delegation, its core
  override, its protocol member and its backend method with a statement of its own on
  `adopted_date`): the four are deleted, 128 lines. The Habits facade's delegation is left:
  it is the adherence-hydrating override of a member every facade inherits, and deleting it
  would leave the unhydrated read answering under the same name.
- **What the three live users see** (one read-only census, counts only): one holds things, two
  hold none. For the one: two ongoing goals (a start, no target) were in no period and are in
  every period from their start on; 73 of 75 tasks have only a due date and 74 are completed,
  each with its completion day, so each is counted as Completed in the period it was completed
  in, where it was counted in the period of its due date; four habits were in the period they were made in and
  are in every period since; one principle with no adopted date was in no period and is in
  every one since it was made; eight choices with no deadline, each closed from the list with
  no decision recorded, were in no period and are each in the periods from the day made to the
  day closed, with the model's score for a choice closed that way (0.3) as the decision quality
  of the period it was closed in; five events are the same events, and Hours Scheduled reads
  their start to end where it read 0.0. For the two who hold nothing, every figure is 0 as it
  was and the decision quality line reads "—" where it read 0.0.
- **Tests.** `tests/unit/services/test_analytics_in_the_period.py` (82 cases: the rule on its
  own, the carried-forward reading in a class of its own, each type's dates over a stub facade
  that owns everything whatever its dates, the report and the page) and
  `tests/integration/test_analytics_in_the_period.py` (23 tests at the real routes on the
  container graph: one learner with 41 things made and moved at the real doors on held days,
  read on a held Wednesday for this week and last week; one learner with a single undecided
  choice; one who owns 101 of each type and 1,001 principles; the yearly review for 2026 and
  2027). On `beb14e531`, in a detached worktree, the unit file does not import (the module
  is new), 94 of the 118 cases of the three re-pointed unit files fail, the whole-set test
  fails, and 18 of the first 21 integration tests fail; the three that pass are premises.
- **Re-pointed tests whose assertions changed meaning,** not only value.
  `tests/unit/services/test_analytics_goal_metrics_read_the_goal.py` and its integration twin:
  `total_active` was "goals in the range read, not completed or cancelled" and is "goals in
  play whose status is active", so a paused goal left it and an archived goal left every
  figure it was counted and averaged in; "a goal with no target date is in no period" became
  "an ongoing goal is in the period and a goal with no dates is in none"; "this month counts
  the goals due in it" became "the goals that have begun". In
  `tests/unit/test_weekly_life_summary_composition.py` the stubs answered a range read and
  ignored its dates; they answer the whole set, and the metric does the dating, so each seed
  carries a date; the two tests of a second, failing completed-goals read are gone with that
  read. `tests/integration/test_nested_records_read_from_stored_nodes.py` held the deleted
  Principles range read to the mapper and holds the whole-set read to it.
  `tests/integration/test_habit_adherence_derived.py`'s facade stub answers under the
  whole-set name.
- **Controls, each failed once on purpose,** each file restored and compared byte for byte.
  Source, against the four unit files: 56 one-line changes to the rule, to the six calls and
  to the yearly review's three reads
  (the carried-forward reading reversed, an undated thing let in, a finished thing kept in
  later periods, a dropped thing let in, each type's start or finishing day swapped for
  another, Active counted as in play, the hours read from the stored duration only, no
  decision read as 0.0, the tile put back, "begun" read as "in the period", each instant
  converted without its guard, and the rest): 55 red. The one that stays green takes the
  "in the period" guard off "begun in the period", which changes nothing while the planned
  end ends no life; the guard is what keeps the reversal of reading 2 to one line. On the
  first pass five more stayed green. Four were holes in the tests, closed by a seed that tells "finished" from
  "finished in the period" (a task completed and a choice decided after the week) and by
  splitting the two principles of the adopted-date test. The fifth was the source: the habit
  call filtered on in play twice, so its argument could be changed with no effect, and the
  second filter is gone. Source, against the route tests: 16 of the same changes, one run
  each, each red (1 to 6 tests), a range read put back in the task metric among them (the
  101st task, both task views). Instrument, unit: the stub facade owning nothing (33 red),
  the metric read for the week before (18), the rule's helper read for the week before (26),
  the clock held a year back (2); the clock held a year on stayed green, because no
  assertion of that file turns on a later day (an overdue task stays overdue), and the route
  tests hold that side. Instrument, routes: "this week"
  asking for last week (13 red), every view asked as the learner who owns one choice (15),
  one copy short of 101 (6, at the premise), the reads made a week on (12), the yearly
  review asked for another year (2). The whole-set test: red with a range read put back,
  and red when it parses another file.
- **The integration tier's report directory.** The `skuel_app` fixture gives the composed
  analytics service a directory under the run's temp path, so a milestone a test reaches
  saves there and not into the working tree's `data/reports/`: 11,075 files before this
  change's integration runs and 11,075 after. `tests/integration/test_skuel_app_fixture.py`
  holds the fixture to a directory outside the tree, and is red with the fixture's line
  taken out.
- **Filed, not built.** The choice review log, and with it a true "Reviewed" figure (since
  built, in #1921). A
  task recorded as completed before the day it was made adds a negative span to the average
  completion time, as it did under the range read. No door refuses an instant no calendar
  day holds in the learner's zone. A
  whole-set read answers at most 10,000 rows and logs a warning when it fills, so an account
  with more of one type than that would lose its oldest from the periods they fall in; the
  cap is `core/services/whole_set_read.py`'s, shared by every such reader, and the largest
  live set is 75. A
  `Principle.is_active` (reading 7). `get_user_items_in_range` is a page of 100 with no
  warning when it fills, outside the whole-set census, at each caller named above.
  `AnalyticsDomain.get_metrics()` has no reader and lists keys no metric writes. No door
  writes the status `failed` for a goal or a task (the tests set it in the graph). A habits
  view reads adherence twice (the whole-set read hydrates it, the metric asks for the rates).
  A choice archived after it was decided is counted as a decision of the period it was decided
  in. The journal metric's `action_items` read stays as filed under #1907.

**Lesson:** a test that is red on the old source sees the change; it does not hold each
line of the new rule. Every decided choice in the first seeds was decided in the week, so
"decided" and "decided in the period" were the same set, and the line that tells them apart
could be deleted with every test green. Mutate each line of a new rule once, and where a
mutation fails nothing, the seed set is missing the thing only that line counts.

## Row 7, measured (2026-12-23, #1913)

`main` was at `e05616b33`.

- **The type probe, for the three at once:** 11 errors in six files, each a production read:
  `completed_path_uids` once (the profile-hub stats), `recently_mastered_uids` twice (the
  life-path momentum), `current_learning_path_uid` eight times (the context dashboard, the
  adaptive path, Askesis' retriever, its suggested actions and its state summary). No write in
  production and no test named any of the three. A control, `enrolled_path_uids` stripped beside
  them, showed 13 lines of its own.
- **The class holds 147 fields.** The `# STAGED:` marks cover the same 47. None of the comments
  row 0 marked "Nothing writes" remains.
- **The rule and the carrier, per field.**

  | Field | Rule | Carrier | Depth |
  |---|---|---|---|
  | `completed_path_uids` | every enrollment whose status is `completed` (`enrollment_completed`); a missing status reads as active | one small row per enrollment (`EnrollmentRow`: the path, the edge's status, `enrolled_at`), a key beside `enrolled_path_uids` in each build's read of the enrollments, read by `populate_path_standing` | both |
  | `current_learning_path_uid` | `current_learning_path`, below | the same rows, and two keys on the row of the held-steps read (`fetch_current_path_steps`: `started_at`, and the uids of the paths holding the step), which both builds already ran | both |
  | `recently_mastered_uids` | the members of `mastered_knowledge_uids`, as the context holds it, whose `mastery_timestamps` entry is at or after the instant the rich build's window opens | no statement change: `populate_recently_mastered` reads two fields the rich build already writes | rich |

  The two rules about an enrollment are `core/models/pathways/enrollment.py`'s, beside the
  LearningPath model. The rich statement also matches a path the user owns; only an
  `ENROLLED_IN` edge has a row, so an owned path is never completed and never current.
- **The current path, line by line.** Among the paths the learner is enrolled in and has not
  completed: (a) the one holding the step most recently put in progress and still held (the
  `IN_PROGRESS` edge's `started_at`); (b) a held step that
  no such path holds (a step in no path, in a path the learner is not enrolled in, or in a
  completed one) is passed over for the next most recent; (c) a step two such paths hold names
  the more recently enrolled of the two (`ENROLLED_IN.enrolled_at`, the first enrollment's
  stamp); (d) steps started at one instant are taken in uid order, and so are paths enrolled at
  one instant; (e) with no held step in any such path, the most recently enrolled; (f) with no
  such path, none. A stamp that is absent or unreadable is the earliest. When the held-steps
  read fails the context holds no step in progress, and the current path follows what the
  context holds: the most recently enrolled.
- **"The context's window", and when a Ku was mastered.** The window is the rich build's own
  (`build_rich(window=...)`, 30 days unless asked otherwise), and only its start is read, as
  `populate_ku_window_entities` reads it for the Kus "mastered in window". The standard build
  has no window, so it writes no `recently_mastered_uids`. A `MASTERED` edge carries its date
  under one of three names by writer: `mastered_at` (the Ku page's Understood button, the
  report pipeline's writer), `achieved_at` (`UserProgressBackend.record_mastery`, which no code calls), and only `last_practiced`
  on an edge the pathways progress door writes (`UserBackend.record_knowledge_mastery`). The
  field reads `mastered_at`, the one the context already holds as `mastery_timestamps`. A
  mastery the pathways progress door wrote is in the mastered set and never recently
  mastered; no page calls that door.
- **Two readings of "mastered", measured, and ruled.** This is what the two builds held when
  this row was measured; [§ One meaning of mastered, measured](#one-meaning-of-mastered-measured-2026-12-24-1914)
  replaced both readings with the edge. On one seeded learner with eight
  `MASTERED` Ku edges and four `IN_PROGRESS` ones: the standard build's
  `mastered_knowledge_uids` held 8 (every `MASTERED` edge, whatever its score) and the rich
  build's held 5 (a score of 0.8 or more, over both kinds of edge). Four Kus scored 0.4 to 0.7
  were in the standard set and not the rich one; one Ku holding only an `IN_PROGRESS` edge at
  `progress` 0.9 was in the rich set and not the standard one. At standard depth those four were
  in the mastered set and the in-progress set at once. `is_blocked` was false at standard depth
  and true at rich, where the learner was blocked by a Ku they marked Understood. The profile
  hub's `knowledge_mastered` read 8 or 5 by the depth it was given. A learner whose path was
  completed by Understood clicks had an empty rich mastered set, and a Ku marked Understood on
  its page (score 0.7) was never recently mastered. Mike ruled the one meaning on 2026-12-23
  ([§ The rulings](#the-rulings)); it was built after this row (#1914), and
  `recently_mastered_uids` followed it with no edit, because it reads the set and
  not the scores (a unit test gives the populator a set that disagrees with the scores).
- **A path can be completed by status while not every step is mastered** (measured: a path of
  two steps, one teaching one Ku and one teaching none; the learner marks the Ku Understood, the
  recount writes `completed`, and the step that teaches no Ku is still held in progress).
  `completed_path_uids` holds that path, as ruled. The two meanings of a completed path are the
  open case file [Enrollment Progress Counts Prerequisite Kus](../enrollment-progress-counts-prerequisite-kus.md).
- **Each reader, before and after** (the seeded learners; the doors stamp with the server's
  clock, so the seed moves each stamp back by a raw write):

  | Door | Depth | Before | After |
  |---|---|---|---|
  | `GET /api/context/dashboard` and `GET /api/context/prediction/future-state` (no page or script calls either) | rich | `learning.current_path` `""` | the path's uid; `""` for a learner with no open enrollment |
  | `GET /api/context/learning/adaptive-path` (no page or script calls it) | rich | `current_path` null | the path's uid |
  | Askesis, a question classified as hierarchical (FULL tier; measured by calling the retriever, the context formatter and the action generator directly, with no model call) | rich | the retrieved context holds `enrolled_paths` 4 and no `current_path`; no path action is suggested | the retrieved context holds `current_path`, the block the model reads gains the line "Current Path: " and the path's uid, and one `continue_learning_path` action is suggested (the Askesis page renders the answer only) |
  | Askesis' state summary (`analyze_user_state`, no production caller) | rich | no `current_learning_path` key | the path's uid |
  | The Insights card "Am I living toward my life path?" (`GET /insights/hub/alignment`) | rich | Momentum 75%, overall 19% | **Momentum 57%, overall 16%** for a learner with two recently mastered Kus and no habit: the learning factor (0.2 a Ku, capped at 1.0) is averaged in only when the set is not empty, so one to three Kus bring a momentum of 0.75 down. The reader's arithmetic is as it was |
  | The profile hub's stats (`get_profile_hub_data`, which no route reaches) | standard | `paths_completed` 0 | 1; `paths_active` still counts every enrollment, the completed one too (4) |

  No door reads any of the three at standard depth except the profile hub.
- **The three live users** (a guarded read of the three fields' sources through the driver
  alone: no service composed, the guard refused no statement). One holds one enrollment, active,
  173 days old, and two steps in progress: one in that path and a newer one in no path. Their
  `current_learning_path_uid` goes from None to `lp.mindfulness-101` at both depths (line (b):
  the newer step is passed over). They see nothing new on any page; an Askesis answer to a
  hierarchical question is written with one more line of context. No user holds a `MASTERED`
  edge to a Ku or a completed enrollment, so the other two fields stay empty for all three, and
  the other two users, who hold no enrollment, see no change at all.
- **The statements.** `CURRICULUM_QUERY` grew by 432 characters to 10,579 and
  `CONSOLIDATED_QUERY` by 241 to 10,243; the held-steps read grew by 111 to
  256. The registry's largest statement is still `tasks_and_goals` (12,327), and
  the plan-cache guard passes for every statement. No new key returns a node: three scalars a
  row, a stamp and a list of uids.
- **The tests.** The rule's table (`tests/unit/models/test_enrollment_standing.py`, 20 tests: each
  line of the rule, the order rows arrive in, ties, an absent and an unreadable stamp, each shape
  a stamp is stored in) and both builders over a faked executor
  (`tests/unit/test_learning_path_and_recent_mastery_fields.py`, 22). Against a graph
  (`tests/integration/test_learning_path_and_recent_mastery_fields_reach_their_readers.py`, 70):
  eleven learners seeded at the doors (enroll, a step put in progress, Understood, the pathways
  progress door, the report pipeline's writer), each at both depths, the two statements' rows
  compared learner by learner, and every reader in the table above. On `e05616b33` they are
  red: the rule's file does not import, 16 of 22 fail in the builders' file, 45 of 70 against
  the graph and 3 of the 10 of the statement equivalence test (the 25 that pass against the
  graph assert a default this row keeps: no completed path, no current path, nothing at
  standard depth). 35 one-line changes to the rule, the populator, the builders' calls and the
  statement text each fail a unit test; 15 to the statements, the row builder and the builders'
  calls each fail a test against the graph, and so do five changed seeds.
- **Found and not fixed.** `UserBackend.record_knowledge_mastery` stamps no `mastered_at`, so
  `mastery_timestamps` and the Kus "mastered in window" miss a mastery from the pathways
  progress door. The momentum arithmetic above (ruled 2026-12-24 and changed in #1916:
  [§ Momentum: mastering knowledge never lowers it, measured](#momentum-mastering-knowledge-never-lowers-it-measured-2026-12-24-1916)).
  The profile hub's `paths_active` counts
  completed enrollments. `get_context_dashboard` echoes its `time_window` and never passes it
  to the build. The rich statement lists an owned path in `enrolled_path_uids` and the standard
  one does not. Askesis prints the current path's uid to the model, not its title. The comment
  on `Interaction.context_learning_path_uid` names a capture nothing performs.

**Lesson:** a tie-break that agrees with the main order in every seed hides the main order. In
the first seeds the step most recently started was also the first by uid, so the line that
reads a step's start could return a constant with every test green; one mutation found it, and
the seeds now name the newest step with the last uid.

## One meaning of mastered, measured (2026-12-24, #1914)

`main` was at `ede96b30e`. Built between row 7 and row 8, on the ruling of 2026-12-23
([§ The rulings](#the-rulings)).

- **The census.** `mastered_knowledge_uids` is named on 54 lines of 26 files under `core`,
  `adapters` and `ui`, `in_progress_knowledge_uids` on 16, `knowledge_mastery` on 55 by word.
  The type probe, with the three stripped from the class at once: 145 errors in 55 files, 84 of
  them production reads (40 of the mastered set, 11 of the in-progress set, 33 of the score
  map); a control, `enrolled_path_uids` stripped beside them, showed 18 lines of its own. The
  probe names the line that reads the map, not a cut made later on a copy of it: the activity
  snapshot's two counts were found by reading each of the 33 sites to its end.
- **The rule.** Mastered is holding a `MASTERED` edge to the Ku. In progress is holding an
  `IN_PROGRESS` edge to it and no `MASTERED` edge. Both at both depths, so the two sets share
  no Ku and the two builds hold the same two sets. The score says how well and never whether:
  a `MASTERED` edge scored 0.4 is mastered, an `IN_PROGRESS` edge at `progress` 0.9 is in
  progress. One definition beside the model, `core/models/pathways/knowledge_standing.py`
  (`knowledge_standing`, `mastered_edge`, `standing_row_by_ku`), called by both populators.
- **A Ku holding both edges** is mastered and only mastered, and its score, date and
  confidence on the rich context are its `MASTERED` edge's, whatever order the two rows arrive
  in. Three sequences at the doors leave both edges on one Ku, and each is seeded: Studying
  then Understood, Understood then Studying (both on the Ku page), and the pathways progress
  door then Understood.
- **The carrier.** No new statement and no new key on the reply: each knowledge row names its
  edge (`edge: type(mastered)`). `KNOWLEDGE_QUERY` already matched both edges and grew by 136
  characters to 4,876. `CONSOLIDATED_QUERY`'s knowledge match takes `IN_PROGRESS` beside
  `MASTERED` and grew by 69 to 10,312; its executor hands on `knowledge_edges`, a list of
  (uid, edge) pairs, where it handed on `mastered_uids`. The registry's largest statement is
  still `tasks_and_goals` (12,327) and the plan-cache guard passes for every statement. No new
  key returns a node.
- **What stays the score's.** `knowledge_mastery`, `mastery_timestamps` and
  `mastery_confidence_scores` are untouched as fields. At rich depth the map holds each Ku of
  either set once; at standard depth it holds the mastered Kus, as before. The readers that
  ask how well read the map and are unchanged: `mastery_average`, the profile hub's averages,
  the life-path knowledge score, the task score's gap, the two synergy reads, the path-step
  substance result, `concepts_needing_review` (0.4 to 0.8), `get_steps_to_reinforce_for_user`,
  and the snapshot's item scores. So are the five "prerequisite met at 0.7" readers and the
  Tasks and Habits planning fallback, below. The ZPD's `assess_zone` reads neither set nor the
  map (it reads `life_path_alignment_score` and `life_path_uid`); its answer is identical for
  every seeded learner.
- **Each reader, before and after.** Three learners seeded at the doors (`clicks`: Understood
  on two Kus, Studying on a third that requires one of them; `page`: the two Ku-page orders
  that leave both edges, beside a Ku in study and one requiring a both-edge Ku; `mix`: the
  pathways progress door at 0.3 and 0.9, the report writer at 0.4, 0.8 and 0.95, Understood,
  a goal requiring six Kus), a fourth with no edge. Every reader was dumped on `ede96b30e` and
  on the branch from the same seed (63 readers of the rich context, 50 of the standard one and 17
  doors for each learner; 13 more readers and two more doors for `mix`, which holds a goal and a
  task); a reader not in the table answered the same on both. The last five
  rows are the readers the build moved onto the sets; their figures are the test file's seed,
  where six Kus require the Ku `clicks` has in study.

  | Reader | Depth | Before | After |
  |---|---|---|---|
  | `mastered_knowledge_uids` | rich | `clicks` none, `page` none, `mix` 4 (the Kus scored 0.8 or more, one of them only in progress at 0.9) | `clicks` 2, `page` 2, `mix` 7: every `MASTERED` edge |
  | `in_progress_knowledge_uids` | rich | every Ku scored under 0.8: `clicks` 3, `page` 4, `mix` 7 (the Understood Kus among them) | `clicks` 1, `page` 2, `mix` 4 |
  | `mastered_knowledge_uids` | standard | every `MASTERED` edge | the same |
  | `in_progress_knowledge_uids` | standard | the mastered Kus scored under 0.8, in both sets at once; no Ku in study (`clicks`: the two Understood Kus) | the Kus in study (`clicks`: the one) |
  | `known_or_engaged_ku_uids()`, the scope entity extraction links within | standard | the mastered Kus (`clicks` 2, `page` 2, `mix` 7) | gains the Kus in study (3, 4, 11) |
  | `is_blocked`, `blocked_knowledge_uids`, `unmet_prerequisites_by_ku()`, the card "What unlocks the most?" (`GET /insights/hub/unblock-first`), Askesis' key blocker and its alert line "Blocked by prerequisites" | rich | `clicks` and `page` blocked by a Ku they marked Understood; `mix` blocked by an Understood Ku | `clicks` and `page` not blocked, the card reads "No prerequisite is holding anything you're learning back right now."; `mix` blocked by the Ku still in study at 0.9 |
  | `ready_to_learn_uids`, `get_ready_to_learn()`, the schedule-aware recommendations, the card "What can I do right now?" | rich | the Understood Kus offered again (`clicks`: both) | what is not mastered with every prerequisite mastered (`clicks`: the Ku in study) |
  | `recently_mastered_uids` | rich | `clicks` none (an Understood Ku scores 0.7) | `clicks` 2: a Ku marked Understood is recently mastered |
  | Momentum on the card "Am I living toward my life path?" (the arithmetic is as row 7 left it; the card's overall figure moves with it) | rich | `clicks` 0.75 with no recently mastered Ku (overall 27%), `page` 0.75 with none, `mix` 0.5125 with two (overall 45%) | `clicks` 0.575 with two (overall 25%), `page` 0.575 with two, `mix` 0.8125 with six (overall 50%) |
  | The grounding line Askesis and the journal open with | both | `clicks` rich "0 concepts mastered, 3 in progress", standard "2 concepts mastered, 2 in progress" | "2 concepts mastered, 1 in progress" at both depths |
  | Askesis' next best action and state score (no model call) | rich | `clicks`: "Unblock your progress", 0.8 | "Build learning foundation", 0.9 |
  | `goal_knowledge_mastered`, `goal_completion_from_graph`, the goal's knowledge completion, a task's missing knowledge | rich | `mix`: 2 of the goal's 6 Kus, 0.3333, missing 4 | 4 of 6, 0.6667, missing 2 |
  | `get_life_path_gaps()`, the critical path, the alignment card's knowledge gaps (its knowledge score reads the map and is unchanged) | rich | an Understood Ku is a gap | it is not; a Ku in study at 0.9 is |
  | The profile hub's `knowledge_mastered` (no route), the learning state's two counts | rich | `clicks` 0 mastered | 2 |
  | The life-path vision's action themes | rich | `clicks` none | "knowledge", "mastery" |
  | `PsContextService.get_ready_to_learn_for_user`: the card "What should I learn next?" (`GET /insights/hub/learn-next`), the daily plan's learning slot, `GET /api/context/learning/adaptive-path` | rich | read the keys of the score map as mastered, so no Ku in study was ever offered. `clicks`: the card led with an untouched Ku at 84% and the daily plan's learning slot held two Kus the learner had not touched; the adaptive path counted 0 mastered and offered the two Understood Kus | reads the mastered set. `clicks`: the card leads with the Ku in study at 97% and the daily plan's learning slot holds it first; the adaptive path counts 2 mastered and offers the Ku in study |
  | The same read, what needs a Ku still in study | rich | `clicks`: the six Kus that require the Ku in study were offered as ready, their prerequisite counted as met | none of the six is offered; the Ku in study is |
  | `PsContextService.get_learning_gaps_for_user` | rich | a goal's Ku in study counted as met | counted as a gap until mastered |
  | The Ku substance result's `mastery_level` (`KuIntelligenceService.calculate_user_substance`) | both | a cut of the score: `mastered` at 0.8, `in_progress` at 0.5, `started` above 0, `unstarted` | `mastered`, `in_progress` or `unstarted`, by the two sets. Nothing reads the label as a string |
  | The admin's activity snapshot, `mastered_count` and `in_progress_count` of its knowledge section (`ActivityReportService.create_snapshot`) | rich | a cut of the score at 0.8 (`clicks`: 0 and 3) | the two sets (`clicks`: 2 and 1). No page renders the two counts and no model reads them: the admin's fragment renders the six Activity domains, the counts ride in the hidden `snapshot_context` when no domain is ticked and are stored with the written report (`metadata.snapshot`); the learner's report page renders the stored section's titles. A stored snapshot keeps the counts it was written with; the live graph holds two reports and neither holds a snapshot |

- **The three live users** (the guarded build of both contexts through the driver alone, on
  `ede96b30e` twice and on the branch; no service composed, the guard refused no statement).
  No user holds a `MASTERED` or `IN_PROGRESS` edge to a Ku, graph-wide. All 146 compared fields
  are equal on the two trees for each user at each depth: nobody sees a change today.
- **The tests.** The rule's table (`tests/unit/models/test_knowledge_standing.py`, 134 tests:
  each line of the rule, every order five edges can arrive in, the both-edge row in both
  orders). Both builders over a faked executor and the readers that hand the sets on
  (`tests/unit/test_one_meaning_of_mastered.py`, 28). Against a graph
  (`tests/integration/test_one_meaning_of_mastered_reaches_the_doors.py`, 27): four learners
  seeded at the doors (Understood, Studying, the pathways progress door, the report writer, the
  goal create door), each at both depths, the three sequences that leave both edges, and each
  door in the table's last five rows. The statement equivalence file gains one test: the
  standard context holds the same two sets as the rich one. Assertions whose meaning changed in
  tests that were there: three in row 7's builders file and seven in its graph file (a Ku
  mastered at 0.4 or 0.7 is mastered and, dated inside the window, recently mastered; the card
  of its seeded learner reads Momentum 78% where it read 57%), the snapshot's unit test (it
  sets the two sets on its context), and the standard read's key (`knowledge_edges`). On
  `ede96b30e` they are red: the rule's file does not import; 21 of 28 fail in the builders'
  file and 19 of 27 against the graph (the eight that pass there are the check of what the
  doors left, the learner with no edge, the shape of the score map, three of the label's six
  cases and `mix`'s snapshot, whose two counts are the same under the cut); 2 of 11 in the
  equivalence file, 3 of 22 and 7 of 70 in row 7's two files, 1 of 36 in the snapshot's, 1 of
  11 in the standard read's. 45 one-line changes to the rule, the two populators, the two
  statements, the executor and the four readers each fail a test: 36 a unit test, the nine to
  the statements and the executor a test against the graph. Eleven changed seeds each fail a
  test against the graph. Two of those first passed and named what was missing: the label read
  as "in progress at 0.5 or more" survived the unit file until it seeded a Ku in study at 0.2,
  and "the Ku in study requires nothing" passed until the blocked test asserted the
  prerequisite it depends on. The 58 integration files that read the context, the two sets or
  the knowledge edges pass, each run alone.
- **Found and not fixed.**
  - *The writers leave both edges.* `KuBackend.mark_mastered`
    (`adapters/persistence/neo4j/backends/curriculum_backends.py:513`, the Understood button)
    leaves an `IN_PROGRESS` edge in place, and `KuBackend.mark_in_progress` (`:492`, the
    Studying button) writes one on a Ku already mastered; the other `MASTERED` writers delete
    it. Measured: `both-su`, `both-us` and `p09-then-u` each hold both. The readers above read
    such a Ku as mastered; the stored edges are untouched.
  - *A Ku in study scores the 0.1 default.* `mark_in_progress` stores `progress_score`; the
    rich statement reads `progress`. Measured: `clicks`' Ku in study is 0.1 on the score map.
  - *The Studying cap counts a mastered Ku's leftover edge* (`count_studying_kus`, read by
    `POST /api/ku/{uid}/mark-studying` in `adapters/inbound/ku_ui.py`) and refuses the sixth
    with a 200 that says nothing. Measured while seeding: a sixth Studying click wrote no edge.
  - *"Prerequisite met" is a score of 0.7 in five readers,* not the mastered set:
    `PrerequisiteChecker.check_prerequisites`
    (`core/services/infrastructure/prerequisite_checker.py:145`),
    `ContextualKnowledge.from_entity_and_context` (`core/models/context_types.py:485`, `:506`),
    `ExerciseService._compute_prereq_readiness` (`core/services/exercises/exercise_service.py:450`),
    `GoalsPlanningService._calculate_readiness_score_static`
    (`core/services/goals/goals_planning_service.py:365`) and `UnifiedRelationshipService`
    (`core/services/relationships/unified_relationship_service.py:922`, `:1010`). Two measured
    cases where they and the set disagree: a Ku mastered at 0.4 (`r04`: met by the set, missing
    by the five) and a Ku in study at 0.9 (`p09`: the reverse). None of the five is changed.
    Ruled 2026-12-24 and changed in #1917:
    [§ A prerequisite is met when mastered, measured](#a-prerequisite-is-met-when-mastered-measured-2026-12-24-1917).
  - *The planning fallback is a how-well rule that can now name an Understood Ku.* With nothing
    in progress, `TasksPlanningService.get_learning_tasks_for_user`
    (`core/services/tasks/tasks_planning_service.py:392`) and
    `HabitsPlanningService.get_learning_habits_for_user`
    (`core/services/habits/habits_planning_service.py:321`) take the Kus scored 0.3 to 0.8 as
    "building". At rich depth an Understood Ku (0.7) was in the in-progress set and is now
    mastered; for a learner with nothing in study the fallback still names it.
  - *Standard depth's score map holds the mastered Kus only,* so `mastery_average` differs by
    depth (`clicks`: 0.7 standard, 0.5 rich). Unchanged.
  - *Ties in the ready-to-learn read have no last order.* `find_ready_to_learn`
    (`adapters/persistence/neo4j/_knowledge_context_mixin.py:429`) orders by readiness, then by
    how many Kus need the Ku, and stops. Measured for `page`: four Kus tied at 0.840, and the
    card "What should I learn next?" led with a different one of them on the two trees and at
    limit 6 and limit 10 on one tree (stable across runs of one tree). No test asserts which
    tied Ku leads.
  - *The momentum arithmetic* (row 7's find) stands; the table has what it now reads.
    Ruled 2026-12-24 and changed in #1916:
    [§ Momentum: mastering knowledge never lowers it, measured](#momentum-mastering-knowledge-never-lowers-it-measured-2026-12-24-1916).
  - *`PsGraphService`'s prerequisite gap analysis* (`core/services/ps/ps_graph_service.py:239`)
    sorts a prerequisite into completed or in progress at a score of 0.8, from a graph read of
    its own and not from the context.
    Changed in #1917, by the same ruling:
    [§ A prerequisite is met when mastered, measured](#a-prerequisite-is-met-when-mastered-measured-2026-12-24-1917).
  - *The window's "mastered" is a stamp.* `populate_ku_window_entities` lists a Ku as mastered
    in the window by its `mastered_at`, not by the set; no writer stamps an `IN_PROGRESS` edge,
    so it names the same Kus. The generated activity report counts "KUs mastered" from that
    label and counts a Ku only viewed in the window as "in progress"
    (`core/services/report/progress_report_generator.py:1114`); both figures are in the prompt
    the FULL tier hands a model.
  - *The learner's report page reads a stored snapshot's knowledge section as "0 total"*
    (`render_domain_summary_card`: the section holds no `count`).
  - *`GET /api/context/learning/adaptive-path` lists `mastered_knowledge` in set order,* which
    differs between runs.

**Lesson:** a census of a field's read sites names the line that reads it, not the rule made
from it. The activity snapshot copies the score map on one line and cuts the copy at 0.8 a
hundred and thirty lines later; read at the first line it was a "how well" reader, and it was
filed as one until a grep for the cut itself found it. Each site is read to the end of what it
does with the value.

## Analytics: a report is downloaded, a milestone saves none, measured (2026-12-24, #1915)

`main` was at `451e47358`. Built between row 7 and row 8, on the ruling of 2026-12-23
([§ The rulings](#the-rulings)). No context field is added, deleted or re-typed; the rider at
the end changes when a cached context is dropped.

- **The census.** The view door (`GET /ui/analytics/view`) read its query and picked its
  report in one `match` of six cases inside the handler. `_save_report` had three callers, the
  three milestone handlers, and they had three, the subscriptions in
  `services_bootstrap/_event_wiring.py`; no route, service or script reads a saved file.
  `report_dir` is read by the constructor and the writer, and set by the integration fixture.
  The service is built by hand in four unit files (three of the knowledge-health facade's
  tests give it no directory) and by `tests/integration/test_analytics_generation_flow.py`.
  As the orchestrator measured it, line numbers apart.
- **The download door.** `GET /ui/analytics/download` takes the view door's query
  (`analytics_domain`, `period`, and `start_date` and `end_date` for a custom range) and
  answers the report's markdown: `text/markdown; charset=utf-8`,
  `Content-Disposition: attachment`, `Cache-Control: no-store`. The file is named
  `{domain}-report-{first day}-to-{last day}.md`: the report's domain and its own two days,
  and no user. One function, `_report_asked_for`, reads the query and picks the report for
  both doors, so the `match` exists once. It is a read: the report is computed for the answer
  and nothing is written on the server.
- **What does not read, and what fails.** A domain or period outside its enum is a bare 400
  at both doors. A custom range that does not read (a date missing, a date that is not one,
  the start after the end) is the form's banner at the view door, where a learner types it,
  and a bare 400 at the download door, whose link the card mints. A report that fails
  downloads no file: the door answers the error's own status (503 for a read that failed,
  500 for a system error) and the text "Report unavailable", with no `Content-Disposition`.
  Signed out, 401.
- **The link.** The result card holds one more control, **Download .md**, beside **View as
  Markdown**. Its address names the report on the card by that report's own domain and dates
  (`period=custom&start_date=…&end_date=…`), whatever period was picked: every period ends in
  `generate_report(user, domain, first day, last day)`, so the file is the card's report read
  again, and a link pressed after midnight does not become the next week's. The door itself
  takes every period value.
- **At 375px** (the card as the bootstrapped test app answers it, saved with the compiled
  stylesheet and opened in headless Chrome with its device metrics set, `window.innerWidth`
  375): the toggle and the link sit on one row, 157 and 129 CSS pixels wide with a gap of 8,
  the link ending at 310 of 375; the page does not scroll sideways, in light and in dark, with
  the markdown shown and hidden. Both controls are 36 pixels tall, as the toggle was.
- **The handlers.** `handle_goal_achieved`, `handle_learning_path_completed` and
  `handle_habit_streak_milestone` stay, stay subscribed, and are empty: each generates no
  report and saves no file, and its docstring says it is the place a milestone report will be
  made. With their bodies went the log line that said "saved to" whether or not a file was
  written, and the tasks report a completed learning path was given for want of a learning
  domain. `_save_report` stays as the service's one file writer, with no caller, and makes the
  folder it writes to; constructing the service no longer makes `data/reports/`.
- **What the bloat detector says** (`./dev bloat`, before and after). Before: no finding, 121
  planned. With the handlers emptied and nothing registered: one WARNING, `_save_report`
  ("Unused service methods (1)", `--check` exits 1), and nothing about the three handlers:
  each name is also defined on another service and is loaded as an attribute where it is
  subscribed, so a detector that matches names calls it live. Registered in
  `PLANNED_METHODS` as `DELAYED`, one entry text for the four: `_save_report` is listed as
  planned (110 to 111) and the three handlers under "liveness unverifiable, name-masked" (64
  to 67); 122 planned, `--check` exits 0. The detector demands the writer's registration and
  not the handlers': theirs is the visible backlog line, by hand.
- **`test_analytics_generation_flow.py` is deleted, and replaced.** Its service had no domain
  reads, so each handler call generated nothing, and each of its 15 tests ended in
  `assert True`: nothing in it could fail. In its place,
  `tests/integration/test_analytics_milestones_make_no_report.py`: each of the three
  handlers is held by the app's own bus (taking it off drops the count by one, and a handler
  subscribed nowhere drops none); a goal, a path and four streak lengths published on that
  bus, and a goal achieved at its status door, each leave the composed service's report
  directory empty and ask for no report; then a report is asked for and handed to the writer,
  and the recorder and the directory both show it.
- **Tests.** `tests/integration/test_analytics_report_download.py`: for each of the 36 pairs
  of domain and period, the view's card, the download asked with the view's own query and the
  download the card links to are one report (the same markdown under one file name, the
  process clock held on the run's instant so the three are asked on one day and at one
  minute), the period is the one picked on that day, and the directory is empty after all 108
  answers; the seeded task is counted and no header names the
  user; five values that do not read; a report whose read fails; POST; signed out.
  `tests/unit/adapters/test_analytics_pages_in_shell.py` runs the view door's period and
  refusal cases at both doors and holds the headers, the name, the link and the two failure
  statuses. `tests/unit/services/test_analytics_report_file_writers.py` holds the handlers on
  a real bus, the constructor and the writer's folder.
  `tests/integration/test_analytics_view_writes_no_file.py` loses the test that a goal achieved
  saves one file. On `451e47358`, in a detached worktree: 34 of the 91 unit
  cases fail (the 57 that pass are the view door's own cases and the reads, which hold what
  is kept), 7 of the 8 milestone tests (the one that passes finds the handlers subscribed, as
  they were), all 10 download tests and the rider's one. The view file's 2 pass: they hold
  what #1911 built.
- **Mutations and controls.** 53 mutations, one added line or one argument each, each file
  restored and compared byte for byte: the function both doors call (12), the view door's two
  refusals (2), the download door (13), the file's name (5), the link and the toggle (8), the
  handlers, the constructor and the writer (9), the four subscriptions (4). 52 turn a test
  red. One turns none and cannot: the media type written without its charset, which
  Starlette adds to a `text/` type, so the header sent is the same. One first survived the
  integration file while the unit file caught it, and named a missing question (the lesson).
  19 controls, each an instrument broken on purpose: the directory read not the one the
  service holds (3), the writer not called (2), the recorder on another method (2), the
  subscription check answering yes to everything, a bus holding no handler, the goal paused
  where it is achieved, a good value where a bad one is asked, the report not failing, the
  download asked for another domain than the view, the request still signed in, no task
  seeded, a GET where a POST is asked, the clock not held, the cache not warm, the step
  read where it is started. Each failed; none stayed green.
- **The rider: starting a step drops the cached context.** `PsMasteryService.mark_in_progress`
  publishes `PathStepEnrolled`, which was subscribed to the default-group enrolment and to
  nothing that drops the cache. Reproduced before the fix, through the cached read the pages
  use (`UserService.get_rich_unified_context`, asserted warm: the cache holds the very object
  read): a learner enrolled in two paths starts a step of the older one at
  `POST /explore/ps/{uid}/progress`, and the next cached read still holds no step and the
  newer path as current, `(set(), [], 'lp….b')`, for up to the cache's five minutes. The fix
  is the event's name in the list subscribed to `invalidate_context_if_user`.
  `tests/integration/test_step_start_reaches_the_cached_context.py` reads `current_ps_uids`,
  `current_path_steps` and `current_learning_path_uid` after a start at each of the two doors
  (`/explore/ps/{uid}/progress` and `POST /api/path-steps/{uid}/start`). The table of handler
  counts per event in `tests/unit/services_bootstrap/test_compose_execution.py` takes
  `PathStepEnrolled` from 1 to 2; the census of the subscription's readers had missed that
  table, and the full unit run found it.
- **The event's siblings, probed through a warm cache on this branch.** A Ku marked
  Understood drops it (`KnowledgeMastered` is subscribed). A step completed by its last Ku
  drops it. **A Ku marked Studying does not:** `KuService.mark_as_studying` publishes no
  event, so the cached context holds no such Ku in `in_progress_knowledge_uids` while a fresh
  build names it. Not the same one-line subscription (there is no event to subscribe), so
  filed. A step marked read (`state=read`) publishes no event and keeps the cache; which
  context field reads a read mark was not traced.
- **Filed, not built.** The Studying door's missing event (above), and the read door's. The
  three handlers' registrations are not demanded by `./dev bloat --check` (above). The two
  controls on the card are 36 pixels tall. `tests/integration/routes/test_link_door_context_invalidation.py`
  says a context is "now cached" after a read without waiting out invalidations still
  pending from its own seeding: read, not measured.

**Lesson:** a check of a period's shape is not a check of which period it is. The download
test first asked only that a year's report run from January 1 to December 31, and the door
answering last year's report passed it; the mutation that found this named the missing
question, which is the day the request was made. A test of a picked thing asks which one was
picked, from a fact the test holds itself.

## Momentum: mastering knowledge never lowers it, measured (2026-12-24, #1916)

`main` was at `c1b77c6e0`. Built between row 7 and row 8, on the ruling of 2026-12-24
([§ The rulings](#the-rulings)). No context field is added, deleted or re-typed, and no
statement changes: one function reads the fields it read before.

- **The census.** The arithmetic is `LifePathIntelligenceMixin._calculate_momentum_score`
  (`core/services/user/intelligence/life_path_intelligence.py`), called once, by the life-path
  alignment in the same file (hub method 7). Its number has six readers there: 0.15 of the
  overall figure, the result's `momentum_score`, a strength at 0.7 or more ("Positive momentum
  toward life path goals"), the line that names the best dimension when none reaches 0.7, a
  gap under 0.5 ("Losing momentum toward life path goals") and a recommendation under 0.5
  ("Build consistent habits to maintain momentum"). Outside the file one production reader
  takes the result's `momentum_score`: the Insights card "Am I living toward my life path?"
  (`ui/insights/hub_cards.py`, door `GET /insights/hub/alignment`).
  `AskesisService.calculate_life_path_alignment` hands the same result on and no route calls
  it. One test held the arithmetic
  (`test_the_life_path_card_reads_the_recently_mastered` in row 7's graph file); the unit
  tests of the card and of its route build the result by hand. No doc or skill stated the
  factors. As the orchestrator measured it, with one reader more (the best-dimension line).
- **The arithmetic before.** Up to four factors, averaged: the share of the active habits on
  a streak of 3 or more (only with an active habit); a workload factor, 0.75 with no load down
  to 0.25 at capacity (always); 0.2 for each recently mastered Ku, capped at 1.0 (only when
  the learner has one); 1.0 less 0.2 for each habit needing reinforcement (only with one).
  The fallback of 0.5 for "no factor" could not be reached: the workload factor is always
  there. So a learner whose other factors average above 0.2 saw the number fall at the first
  mastered Ku: with no habit and no load, 0.75, then 0.475, 0.575, 0.675, 0.775, 0.875 for
  one to five.
- **The rule.** The score is the average of the habit, workload and at-risk factors, or the
  average of those with the learning factor when that is the larger. That is the ruling in
  one expression: the average with the factor is the larger exactly when the factor is at or
  above the average without it. At the average exactly the two are one number, so nothing
  turns on which is taken. A learner with no recently mastered Ku has a learning factor of 0,
  below any average the others make (the workload factor is at least 0.25, among at most
  three), so it is left out as it was. The unreachable 0.5 is gone. Nothing else is changed:
  the other three factors, the 0.2 a Ku and its cap, the window, the 0.15 and the three
  thresholds.
- **Every number is the old one or the old one without the factor.** Over a grid of 2,268
  learners (six sets of habit streaks, seven loads from 0 to 1.5, none to five habits at risk,
  none to eight recently mastered Kus), compared with `==`: 1,812 scores are the number
  `c1b77c6e0` computes, bit for bit, and 456 are the number it computes for the same learner
  with no recently mastered Ku, each of them higher than what it computed. No third case. The
  largest fall the old arithmetic made on the grid was the first one: 0.275, for the learner
  with nothing but one mastered Ku.
- **The same seeds, before and after.**

  | Seed | Before (`c1b77c6e0`) | After |
  |---|---|---|
  | The door, click by click: a new learner with a life path and nothing else marks five Kus Understood, reading the card after each | Momentum 75%, then 48%, 57%, 68%, 78%, 88%; overall 19%, then 15%, 16%, 18%, 19%, 21% | Momentum 75%, 75%, 75%, 75%, 78%, 88%; overall 19% until the fifth click, then 21% |
  | Row 7's reader row: two recently mastered Kus and no habit | Momentum 0.575, overall 0.16125 (57%, 16%) | 0.75 and 0.1875 (75%, 19%): what the card read before row 7 wrote the field |
  | Row 7's seeded learner as it stands since #1914: four recently mastered Kus | 0.775, the card 78% | the same: 0.8 is above 0.75 |
  | The same learner over a week's window: three | 0.675 | 0.75 |
  | #1914's `clicks`: two Understood Kus, a life path | 0.575; the card Momentum 57%, overall 25%, strength line "Best alignment in momentum dimension (57%)" | 0.75; Momentum 75%, overall 27%, "Positive momentum toward life path goals" |
  | #1914's `page`: two (no life path, so no card) | 0.575 | 0.75 |
  | #1914's `mix`: six, so a learning factor of 1.0, which no average is above | 0.8125, overall 50% | the same |

  The last three rows are that section's own seed run again on both trees: of 4,269 values
  compared over 87 readers and doors, four learners and both depths (clock values, list order
  and generated uids left out), six differ, and they are the six in those rows. The second
  row is the unit test's learner, since the tree no longer reads that seed as two.
- **The two other numbers called momentum, measured and not changed.** For one learner with
  a life path, a task applying a Ku of it, a completed task and a habit, read before and
  after each of five Understood clicks (two of them on the life path's own Kus): the
  five-dimension alignment's momentum (`LifePathAlignmentService._calculate_momentum`, read
  at `GET /api/lifepath/alignment`) is 0.8 at every read, and Askesis'
  (`calculate_momentum`, `core/services/askesis/state_scoring.py`) is 0.0333 at every read
  and both depths. Neither can move with a mastery: the first counts the tasks and habits
  made in two weeks that apply the path's knowledge, and the second reads the completed
  tasks, the habit streaks and `learning_velocity_by_domain`, which nothing writes. The
  second averages that unwritten velocity in as 0.0 for every learner
  ([per-domain progress design](../per-domain-progress-design.md)).
- **The three live users** (the guarded build of the rich context through the driver alone,
  once from a worktree of `c1b77c6e0` and once from the branch; no service composed, the
  guard refused no statement). No user has designated a life path, so the card shows each of
  them "You haven't designated a life path yet" and no Momentum, before and after. The
  function's own number is 0.275 for one user (four active habits, none on a streak, all four
  at risk, a workload score of 0.25 over that user's 300-minute day) and 0.75 for the other
  two, the same on both trees. No user holds a recently mastered Ku. (Corrected in #1919,
  re-measured with each user's own node: the figure first written here, 0.15 at a workload
  score of 1.0, was read by a tool that built the context for a stand-in user with the
  default 60-minute day: [§ The workload score counts what is left of today, measured](#the-workload-score-counts-what-is-left-of-today-measured-2026-12-24-1919), "A figure corrected".)
- **The tests.** `tests/unit/test_life_path_momentum.py` (533): the table for a learner with
  no habit and no load, none to six Kus; a low average that one Ku raises; the factor at the
  average exactly; each of the other three factors alone and each held against the learning
  factor; the property over 252 learners (one more mastered Ku never lowers the score, none
  to eight); the ruling worked by hand for the same 252; and method 7's overall figure,
  strength and gap for a learner's first three Kus. The door: in
  `tests/integration/test_one_meaning_of_mastered_reaches_the_doors.py`, a fifth learner
  designates a life path at `POST /api/lifepath/designate`, marks five Kus Understood at the
  Ku page's control and reads `GET /insights/hub/alignment` after each; each read waits out
  the invalidator and checks that the cached context the card is about to read holds the
  click. Row 7's graph file keeps `(0.75 + 4 * 0.2) / 2` and takes 0.75 for the week's
  window. On `c1b77c6e0`, in a detached worktree: 472 of the 533 fail (232 of the property's
  252 learners: the 20 that pass are the ones whose other factors average 0.2 or less, where
  one Ku never lowered anything), the door test fails at the first click (48%), and row 7's
  test fails on the week's window (0.675).
- **Mutations and controls.** 42 one-line changes to the function, the file restored and
  compared byte for byte after each: 41 fail a unit test, each of them a hand-worked table
  with the property and the worked ruling left out. One fails none and cannot: the learning
  factor summed last, which changed no score for any learner tried. The old arithmetic put
  back fails the property, the door test and row 7's test. Run against the two tests that read the card, "always the average without
  the factor" and "the smaller of the two" fail both; the factor counted from the mastered
  set and not the recently mastered one fails row 7's (its learner holds older masteries) and
  passes the door test, whose learner mastered everything today. 15 controls, each an
  instrument broken on purpose: the seed's Kus, streaks, load and at-risk habits not written
  (4), the property asked for a strict rise, the equality case moved off the average, the
  grid one load short, the hand-worked ruling leaving the factor out always and averaging it
  in always (2), no life path in the reader test and at the door (2), the third click not
  made, the card read with no wait, another learner's card read, the week asked as 30 days.
  Each failed; none stayed green.
- **Found and not fixed.** The property alone does not hold the rule: "the factor always in
  the average, 0.0 with no Ku" never falls with a mastered Ku either, and lowers every
  learner's number; 38 of the 42 changes pass the property test alone (one of them the
  change that alters nothing). The tables hold the rule. The card's cached context is dropped by the invalidator's pause after the click,
  not by the click: a card read with no wait showed the context before the click (the
  control above). Askesis' `calculate_momentum` averages in a velocity nothing writes.

**Lesson:** a property that states what a ruling is for is satisfied by rules the ruling did
not choose. "Mastering never lowers the number" holds for the rule that counts the factor
always and for the one that takes the smaller average; only the worked table told them from
the rule that was ruled. Test the purpose and the rule, each with its own instrument.

## A prerequisite is met when mastered, measured (2026-12-24, #1917)

`main` was at `0b6c09208`. Built between row 7 and row 8, on the ruling of 2026-12-24
([§ The rulings](#the-rulings)). No context field is added, deleted or re-typed and no
statement the user context is built from changes: the readers ask a set the context already
holds.

- **The census.** Six readers decided whether a prerequisite is met from a score. Five cut it
  at 0.7: `PrerequisiteChecker.check_prerequisites`
  (`core/services/infrastructure/prerequisite_checker.py`),
  `ContextualKnowledge.from_entity_and_context` (`core/models/context_types.py`),
  `ExerciseService._compute_prereq_readiness`
  (`core/services/exercises/exercise_service.py`),
  `GoalsPlanningService._calculate_readiness_score_static`
  (`core/services/goals/goals_planning_service.py`, the check's arithmetic written a second
  time) and `UnifiedRelationshipService`'s two helpers
  (`core/services/relationships/unified_relationship_service.py`). The sixth,
  `PsGraphService.analyze_knowledge_gaps` (`core/services/ps/ps_graph_service.py`), cut at 0.8
  on rows of its own read. Under the check: its two convenience readers, the
  learning-requirements block (`build_learning_requirements`), the task and goal contextual
  types and the task planner's pass-through. No production caller passed the check's
  threshold. Readers that already asked the edge, untouched: the path-step prerequisite gate,
  `UserContext.unmet_prerequisites_by_ku`, the ready-to-learn and learning-recommendation
  statements, `TasksProgressService.check_prerequisites`, the learning-path recommendation
  engine and the knowledge coverage count.
- **The rule.** A required Ku is met when it is in `context.mastered_knowledge_uids`: the
  learner holds the `MASTERED` edge, the same set at both depths
  ([§ One meaning of mastered, measured](#one-meaning-of-mastered-measured-2026-12-24-1914)).
  An `IN_PROGRESS` edge at any score, no edge, and a uid no node holds are not met. No reader
  compares a score to decide it. The gap analysis holds no context: each row of its read
  names its edge (`type(m) as edge` on `query_user_mastery_for_prereqs`, which it alone
  reads) and it asks `mastered_edge`; a step holding both edges is completed whichever row
  arrives first, and a row with no score no longer fails the read.
- **The share.** The check's one parameter, `mastery_threshold=0.7`, was two things: the score
  at which a Ku counted, and the share of its prerequisites a thing needs met to be ready.
  The first is gone. The second is `PrerequisiteReadiness.SHARE_MET_WHEN_READY` (0.7,
  `core/constants.py`), read by `PrerequisiteResult.is_ready`, `ContextualTask.can_start`,
  `ContextualEntity.is_ready`'s default, `ContextualExercise.is_ready` and the plan's task
  read. The parameter is deleted from `check_prerequisites`, `calculate_readiness_score`,
  `build_learning_requirements` and `TasksPlanningService._calculate_readiness_score`;
  `DEFAULT_MASTERY_THRESHOLD` and the goals planner's second copy are deleted, and the stalled
  read takes the check's score. Held by exact comparison on `0b6c09208` and the branch: the
  goals copy equalled the check's score with `==` for ten seeded reads and 5,000 generated
  ones; and for 1,500 generated learners whose scores and edges agree about every Ku
  (mastered exactly when scored 0.7 or more), every answer of the check, its convenience
  readers, the planner's pass-through, the learning requirements and the three contextual
  types is equal on the two trees, a reason's percentage left out. Separating the two changes
  no answer; only the rule does. The 0.7s that stay literals mean something else (an urgency,
  a priority, a relevance, the "competent" label of how well a Ku is known) or are the share
  written inside a statement (`find_ready_to_learn`, `find_learning_recommendations`).
- **Each reader, before and after.** One learner seeded at the real doors
  (`tests/integration/test_prerequisite_met_when_mastered_reaches_the_doors.py`): `low`
  mastered at 0.4, `high` at 0.95, `unscored` mastered with no score, `both` holding both
  edges (0.7 and 0.9), `study` in study at 0.9, `early` at 0.3, `none` with no edge, `never`
  a uid no node holds. Each answer below was read from a detached worktree of `0b6c09208`
  and from the branch with one tool, and each "after" is asserted from a table worked by
  hand.

  | Reader | Door, depth | `0b6c09208` | Branch |
  |---|---|---|---|
  | The check over the eight | under the rows below | rich: 4 of 8, missing `low`, `early`, `none`, `never` (`study` met), "Missing knowledge: … (40% mastery)". Standard: 3 of 8, `study` missing too | both depths: 4 of 8, missing `study`, `early`, `none`, `never`; "Missing knowledge: …", no percentage |
  | The plan's task read | the daily plan and `/api/context/next-action`, rich | `t-app-low` (applies `low`) withheld, `t-app-study` (applies `study`) offered | `t-app-low` offered at readiness 1.0, `t-app-study` withheld |
  | A goal's learning requirements | `/api/goals/stalled`, `/api/goals/achievable`, standard | `g-three` (requires `low`, `study`, `none`): 0% mastered, three gaps, 6 hours. `g-met` (`low`, `unscored`): 50%, gap `low`, not ready to start | `g-three`: 33.3%, gaps `none` and `study`, 4 hours. `g-met`: 100%, no gap, ready to start |
  | A stalled goal's readiness | `/api/goals/stalled`, standard; the read at both depths | door: `g-three` 0.0, `g-met` 0.5, `g-unmet` (requires `study`) 0.0. Rich: 0.333 (gaps `low`, `none`), 0.5, and `g-unmet` 1.0, ready | both depths: 0.333 (gaps `none`, `study`), 1.0, 0.0 |
  | A Ku's prerequisites | the rows of the Insights card "What should I learn next?", rich | `need-low` (its one prerequisite is `low`): "prerequisites pending". `need-study` (`high`, `unscored`, `both`, `study`): no badge | `need-low`: no badge. `need-study`: "prerequisites pending", "Missing prerequisite: …study" |
  | A pending revision | the daily plan, rich; the exercise requires `low`, `high`, `study`, `none` | blocked by `low` and `none`, readiness 0.5 | blocked by `none` and `study`, readiness 0.5 |
  | The gap analysis on a step | none (staged) | fails: "'>=' not supported between instances of 'NoneType' and 'float'" (a step in study holds no score) | of seven steps: three completed (one of them holding both edges), three in study (one of them to 0.9), one gap; readiness 3/7, "not_ready" |
  | What is blocked | none (staged) | `t-waits-low` blocked, "Requires knowledge mastery: …low (70% needed, you have 40%)"; `t-waits-study` blocked at standard depth only | `t-waits-study` blocked at both depths, "Requires knowledge mastery: …study"; `t-waits-low` not blocked |

  Where the two depths disagreed on `0b6c09208` (the check's score, a stalled goal's readiness
  and gaps, what is blocked), they now agree, and a test asserts each pair equal.
- **The plan's task read, plainly.** It takes the Kus a task *applies* (`APPLIES_KNOWLEDGE`)
  as its knowledge prerequisites and does not read `REQUIRES_KNOWLEDGE`. On `0b6c09208` it
  withheld `t-app-low`, a task applying a Ku the learner mastered at 0.4, and offered
  `t-app-study`, a task applying a Ku still in study at 0.9. On the branch it offers the
  first and withholds the second: the read is unchanged but for how "met" is decided. Which
  edge is a task's knowledge prerequisite was ruled on 2026-12-24 and is built in #1918:
  [§ A task's prerequisites are what it requires, measured](#a-tasks-prerequisites-are-what-it-requires-measured-2026-12-24-1918).
- **The prototype held.** The review ahead of the build read every reader for five seeded
  learners on `0b6c09208` and again under a patched prototype of the rule. The same read on
  the branch: 272 of 279 answers equal the prototype's once timestamps and generated uids
  are left out, four differ only in the order of one set
  (`/api/context/learning/adaptive-path`, filed under #1914), and three are the gap analysis
  and its rows, which the prototype did not cover and which answer what was worked by hand
  beforehand (two completed, two in study, one gap).
- **Texts.** "Missing knowledge: {uid} ({NN}% mastery)" is "Missing knowledge: {uid}", and
  "Requires knowledge mastery: {uid} (70% needed, you have {NN}%)" is "Requires knowledge
  mastery: {uid}". "Missing prerequisite: {uid}", the badge "prerequisites pending" and the
  plan's warnings are as they were. Neither changed text reached an HTTP door in any seeded
  read: a goal's `blocking_reasons` came back empty at both goal doors.
- **The three live users** (the guarded count through the driver alone; no service composed,
  the guard refused no statement). No answer moves: no user holds a `MASTERED` or
  `IN_PROGRESS` edge to a Ku (graph-wide, two `IN_PROGRESS` edges to path steps and no
  `MASTERED` edge), no task, goal or exercise holds a `REQUIRES_KNOWLEDGE` edge, no Ku
  requires another, and the eight `APPLIES_KNOWLEDGE` edges are inferred ones on one user's
  completed tasks, which the plan does not read.
- **The tests.** `tests/unit/test_prerequisite_met_when_mastered.py` (60): the table at both
  depths for the check, its convenience readers, the learning requirements and the three
  contextual types; the share at its edge (7 of 10 ready, 69 of 100 not) for the check, a
  task, a goal, an exercise and the plan's task read; no reader takes a threshold; how well
  stays the score; the gap analysis over rows in both orders. The graph file (20) seeds at
  the doors and reads each reader of the table above. Three unit files and one graph file
  that seeded a score to mean "met" seed the set, with the scores pointing the other way.
  On `0b6c09208`, in a detached worktree: 38 of the 60 fail and 12 of the 20; of
  the edited files, the tests that still pass assert nothing about "met" (an empty context,
  no requirement, a time estimate, a failed lookup).
- **Mutations and controls.** 43 one-line changes to the rule and the share, the file
  restored after each: every one fails a test. Two first passed the graph file and each named
  a missing seed: a reason naming a mastered Ku (no blocked task required one: `t-waits-mixed`
  added), and the gap analysis cut again at 0.8 (the door that puts a step in study stores no
  `progress` on the edge, so no step seeded at the doors disagreed with its edge: `g-far`, a
  step in study at 0.9, added by hand). Nine controls, each an instrument broken on purpose (the check and a
  Ku's prerequisites inverted, the share set to nothing, a Ku with no prerequisite read as
  unmet, how well read off the edge, `can_start` blind to an override, and three seeds:
  `low` reported at 0.8, `both` never mastered, the unscored edge given a score): each failed.
- **Found and not fixed.**
  - *ZPD counts a prerequisite met when the learner has engaged with it,* not when mastered
    (`adapters/persistence/neo4j/zpd_backend.py`, `met_prereqs`;
    `ZPDService._compute_readiness_scores`). Ruled on 2026-12-24 to stay: its zone is built from lived engagement on purpose. Its
    wording changes to "prerequisites engaged" when ZPD is next changed.
  - *What is blocked never names a thing held back by knowledge alone.*
    `get_blocked_for_user` (staged, no caller) reads blocked as a readiness under 0.5, and half
    of that readiness is the share of prerequisite tasks done, 1.0 with none. Recorded on its
    registration.
  - *The gap analysis has cuts of its own* on the share of prerequisites completed (0.8
    "ready", 0.5 "needs_work"), and the learning recommendations label a share of 0.9 "All".
    Neither decides whether one prerequisite is met; both are left.
  - *A reason names a uid where a title would read better* ("Missing knowledge: ku.…").
  - *The pathways progress door writes the edge by a score* (`adapters/inbound/pathways_api.py`:
    `completed and mastery_level >= 0.8` is `MASTERED`, anything else `IN_PROGRESS`). It
    decides which edge is written, not whether a prerequisite is met.
  - *Two constants say "mastered" of a score and decide nothing here:* `MasteryLevel.DEFAULT`
    ("Default threshold for "mastered" status", one reader, the life-path alignment in
    `core/services/askesis/user_state_analyzer.py`) and `SystemConstants.MASTERY_THRESHOLD`
    (`core/models/enums/metadata_enums.py`, no reader).
  - *The planning fallback* (the Kus scored 0.3 to 0.8, read when nothing is in study) is as
    #1914 left it.

**Lesson:** a mutation that survives where no door can write the state that would kill it is
still a missing seed. Every step edge seeded at the doors agrees with a cut of its score (a
derived mastery scores 1.0, a step put in study holds no `progress`), so the graph file
passed with the gap analysis cut at 0.8 until a step was seeded by hand at 0.9. The doors
bound what a learner holds today, not what the next writer will store.

## A task's prerequisites are what it requires, measured (2026-12-24, #1918)

`main` was at `db6a25296`. Built between row 7 and row 8, on the first of the two rulings of
2026-12-24 ([§ The rulings](#the-rulings)); the second, on ZPD, builds nothing. No context
field is added, deleted or re-typed: the class holds 147 fields and 47 staged marks, as
before. One statement the rich context is built from gains one key on a row it already
projects.

- **The census.** One reader took the Kus a task applies as its knowledge prerequisites:
  `TasksPlanningService.get_actionable_tasks_for_user`
  (`core/services/tasks/tasks_planning_service.py`), the daily plan's task read. It read
  `graph_context["applied_knowledge"]` once and used the list three times: for the readiness
  that withholds a task, as the `prerequisite_knowledge=` of the `ContextualTask` it builds
  (so `learning_gaps`, `blocking_reasons`, `learning_requirements` and `dependency_count`
  spoke of applied Kus), and as what the task practises. One production caller, the daily
  plan (`get_ready_to_work_on_today`), behind the Insights card and
  `/api/context/next-action`. The other readers that hand a task's Kus to the check were
  read to the end and already pass required ones: the planner's dependency read
  (`get_task_dependencies_for_user`), the task intelligence lens, the scheduling service's
  create gate, `TasksProgressService.check_prerequisites` and the staged
  `get_blocked_for_user`. `get_learning_tasks_for_user` passes applied Kus only as what the
  task practises. The habits planner hands a habit's applied Kus to no check. Of the ten
  test files that call the read, five replace it with a stub, two seed a task row by hand
  (`tests/unit/test_prerequisite_met_when_mastered.py`, which made a task ready by its
  applied Kus and now seeds required ones, and
  `tests/unit/services/test_planners_pass_over_unread_nodes.py`, which seeds an empty
  `graph_context`), and three run it over a real context: two whose tasks hold no knowledge
  edge, and #1917's graph file, whose tasks apply Kus and whose assertion is rewritten.
  Text that said the read takes applied Kus: the read's
  docstring, `docs/patterns/CONTEXT_FIRST_RELATIONSHIP_PATTERN.md` and the plan table of the
  `user-context-intelligence` skill.
- **The rule.** A task's prerequisites are the Kus it requires and the tasks it depends on.
  A required Ku is met when the learner has mastered it, a task when it is completed
  ([§ A prerequisite is met when mastered, measured](#a-prerequisite-is-met-when-mastered-measured-2026-12-24-1917)),
  and the read offers a task at `PrerequisiteReadiness.SHARE_MET_WHEN_READY` (0.7) of them
  met. The Kus a task applies are what it practises: the read hands them to
  `ContextualTask.applies_knowledge` and to nothing that decides. The `ContextualTask` of an
  offered task speaks of the same prerequisites as the readiness that offered it.
- **Where the required Kus come from.** The task's row in the rich context:
  `graph_context["required_knowledge"]`, one more key on the row `TASKS_AND_GOALS_QUERY`
  already projects for each task (`adapters/persistence/neo4j/user_context_queries.py`),
  beside `subtasks`, `dependencies`, `applied_knowledge` and `contributing_goals`. One
  `OPTIONAL MATCH` and one `WITH`; no new statement, no new field, no read per task. The
  grain and the gates, each held on a seed:
  - *A Ku, as written.* The edge is read to a `:Ku`. Nothing is rolled down from a step:
    a required edge written by hand to a PathStep is not read, whether the learner has
    mastered the step or never met it. No door writes such an edge (every door that writes a
    task's knowledge links admits a Ku only), and a step's uid is in no learner's mastered
    set, so reading one would withhold the task for good.
  - *The confidence floor,* as for every other edge on the row: an edge at 0.5 is not read,
    one at 0.7 is, one holding no confidence is (the doors write none).
  - *The far-end gate,* as for every other edge on the row: an edge to a Ku in draft or to
    another user's Ku is not read. So a task requiring a draft Ku is offered: nobody can
    master a Ku they cannot open, and a task that waited on one would wait until an author
    published it. The create door refuses both targets; each was seeded by hand.
- **The read, before and after.** One learner seeded at the real doors
  (`tests/integration/test_task_prerequisites_are_what_it_requires_at_the_doors.py`): `low`
  mastered at 0.4, `high` at 0.95, `unscored` mastered with no score, `study` in study at
  0.9, `none` and `need` with no edge. Each answer was read from a detached worktree of
  `db6a25296` and from the branch with one tool; each "after" is asserted from a table
  worked by hand.

  | Task | Door | `db6a25296` | Branch |
  |---|---|---|---|
  | `t-app-none`: applies `none` | create | withheld | offered at 1.0, practises `none` |
  | `t-app-low`: applies `low` | create | offered at 1.0, one prerequisite (`low`) | offered at 1.0, no prerequisite, practises `low` |
  | `t-req-low`: requires `low` | create | offered at 1.0, no prerequisite | offered at 1.0, one prerequisite (`low`) |
  | `t-req-study`: requires `study` | create | offered at 1.0 | withheld |
  | `t-req-2of3`: requires `low`, `high`, `none` | create | offered at 1.0 | withheld (0.667) |
  | `t-req-3of4`: requires `low`, `high`, `unscored`, `none` | create | offered at 1.0, no gap | offered at 0.75, gap `none`, "Missing knowledge: …none", four prerequisites |
  | `t-both-none`: applies and requires `none` | create | withheld (by what it applies) | withheld (by what it requires) |
  | `t-req-low-and-dep`: requires `low`, waits on an open task | create | withheld (0 of 1) | withheld (1 of 2) |
  | `t-low-and-done`: requires `low`, waits on a completed task | create | offered at 1.0, one prerequisite | offered at 1.0, two prerequisites |
  | `t-none-and-done`: requires `none`, waits on a completed task | create | offered at 1.0 | withheld (1 of 2) |
  | `t-updated`: requires `study`, `low` | update, replacing | offered at 1.0 | withheld (1 of 2) |
  | `t-update-cleared`: required `study`, cleared | update, `[]` | offered at 1.0 | offered at 1.0 |
  | "Learn: …need": applies `need` | goal → tasks | withheld | offered at 1.0, practises `need` |
  | "Learn: …study": applies `study`, requires `none` | goal → tasks | withheld (by what it applies) | withheld (by what it requires) |
  | `t-hand-atfloor`: requires `none` at confidence 0.7 | by hand | offered at 1.0 | withheld |
  | `t-hand-lowconf`: requires `none` at confidence 0.5 | by hand | offered at 1.0 | offered at 1.0 |
  | `t-hand-draft`, `t-hand-theirs`: require a draft Ku, another user's Ku | by hand | offered at 1.0 | offered at 1.0 |
  | `t-hand-step-done`, `t-hand-step-idle`: require a step, mastered and never met | by hand | offered at 1.0 | offered at 1.0 |
  | `t-app-over`: applies `none` at confidence 0.9 | by hand | withheld | offered at 1.0, practises `none` |
  | `t-app-under`: applies `none` at confidence 0.5 | by hand | offered at 1.0, practises nothing | offered at 1.0, practises nothing |
  | The second learner's plan (mastered nothing; one task applies `none`, one requires it) | daily plan, `/api/context/next-action` | the task that requires | the task that applies |
  | A context built by `build()` | the read | fails: "Task … is in active_task_uids but missing from entities_rich['tasks']. Context is inconsistent - MEGA-QUERY may have failed or been incomplete." | fails: "Operation 'get_tasks_by_goal' requires rich context. Build via UserContextBuilder.build_rich() instead of build()." |

  Eight tasks requiring and applying nothing (`t-free`, `t-first`, the two under a goal, the
  four the create door made with no edge, see the doors below) and the 24 "Progress check"
  tasks the goal → tasks door made are offered at 1.0 on both trees. An applied link under
  the confidence floor is not on the row before or after, so it neither withheld a task
  before nor names what it practises now.
- **What else the statement answers: nothing moves.** The statement is run with the new
  read and with it taken out of the text (the statement as `db6a25296` holds it, 12,327
  characters, checked), for the seeded learner: every other key of every task row, every
  goal row, the uid lists and the progress counts are equal, and every task row holds the
  new key. The seed of `tests/integration/test_rich_context_statement_equivalence.py` gains
  a required Ku at 0.85, one under the floor and a required step on one task; its pinned
  baseline changes by that key on the two task rows and by nothing else.
- **The plan cache.** `TASKS_AND_GOALS_QUERY` was 12,327 characters with 9 `OPTIONAL MATCH`
  and 13 `WITH`; it is 13,413 with 10 and 14. This is one more key on a row the statement
  already projects, not a statement of its own. Measured on the integration image (kernel
  2026.11.0), caches cleared before each three runs, milliseconds to the first record:
  the built statement six times 637 to 844 first, 2 second, 1 or 2 third; the text without
  the read six times 605 to 800, 1 or 2, 1. The tracked guard
  (`tests/integration/test_user_context_plan_cache.py`) passes before and after, 15 of 15.
  The edge on that server is a length of statement text, the same for both texts: padded
  with one trailing comment line, each is served from the cache at 65,516 characters
  ([547, 1, 1] and [456, 1, 1]) and planned again at 65,517 ([772, 168, 191] and
  [585, 131, 133]). The statement moves from 18.8% of that length to 20.5%. A count of clauses
  does not find the edge: grown with further copies of the new read, a text of 77 `WITH`
  and 65,374 characters is served from the cache and one of 76 `WITH` and 65,663 characters
  is planned again. A comment counts toward the length like a clause. The live server's
  edge was not measured.
- **The doors.** Three doors write a task's `REQUIRES_KNOWLEDGE` edge: task create and task
  update (`prerequisite_knowledge_uids`; update replaces the set and `[]` clears it) and the
  goal → tasks door (`POST /api/context/goal/tasks`: for each Ku the goal requires and the
  learner has not mastered it makes one task that applies that Ku and requires the Ku's own
  unmet prerequisites). None is on a page: no form field, vault
  key or DSL tag writes the edge; the vault and the DSL write applied knowledge only. So a
  learner who uses only the pages has no task withheld by knowledge after this PR: a task
  they made applies Kus or holds none. The create door admits a Ku the learner can open and
  nothing else: asked for a draft Ku, another user's Ku, a step or a uid no node holds, it
  makes the task and writes no edge (four seeded, each read back).
- **A standard context is refused by name.** The read took a rich context by annotation
  only; handed one built by `build()` it failed on its first active task with a message
  about an inconsistent context. It now asks the context's strict accessor for the goals'
  tasks before reading any task, the way the hub's synergy read does, and fails with the accessor's
  message naming `build_rich()`. A rich context holding no task under a goal is not
  refused (a control). The read's one production caller, the daily plan, hands it a rich
  context.
- **The three live users** (the guarded count through the driver alone, before the build and
  again after; no service composed, the guard refused no statement). No answer moves: 75
  tasks, all one user's, one of them open; no task holds a `REQUIRES_KNOWLEDGE` edge; no
  open task holds an `APPLIES_KNOWLEDGE` edge (the eight in the graph are inferred ones on
  completed tasks). The built statement and the text without the read, three runs each and
  then three more, for each user (5.27-aura, nothing cleared): user 0, without the read
  [774, 1, 2] then [1, 1, 2], built [829, 1, 1] then [2, 1, 2]; users 1 and 2, who hold no
  task, 1 or 2 ms on every run of both texts but two, one of each text for user 1 (137 and
  143 ms, the second of its three).
- **The tests.** `tests/unit/test_task_prerequisites_are_what_it_requires.py` (10): a table
  worked by hand (applied alone, required alone, both, two of three, three of four, a task
  waiting on an open and on a completed task), what the offered task's `ContextualTask`
  says, mastering the required Ku against mastering the applied one, the goals a task
  contributes to, the refusal and its control. The graph file (12) seeds the table above at
  the doors and by hand and reads the row, the read, the statement with and without the new
  read, the daily plan and `/api/context/next-action`. On `db6a25296`, in a detached
  worktree: 8 of the 10 fail (the goals test and the control pass) and 10 of the 12 (the two
  that pass check the seeds); one test fails in each of four edited files (the plan read's
  share in `tests/unit/test_prerequisite_met_when_mastered.py`, which seeded applied Kus as
  prerequisites; the plan read in #1917's graph file; the equivalence baseline; the row's
  keys in `tests/integration/test_rich_user_context_pattern.py`).
- **Mutations and controls.** 32 one-line changes, the file restored after each: 18 to the
  read (the old rule, each list handed to the wrong reader, the lenient accessor, the goal
  lookup, the share) and 14 to the statement (the applied edge read as required, the keys
  crossed, the floor and the gate taken off or pointed at another alias, a step rolled down,
  `MATCH` for `OPTIONAL MATCH`, a null reference). Every one fails a test. The 18 to the
  read were then run against the graph files alone: five passed. Four named a missing seed,
  now added (no task waited on a completed task, so the count of what a task waits on and a
  `ContextualTask` built with no dependency tasks were unheld; no task of the learner's own
  sat under a goal, so the goal lookup was unheld), and each then fails. The fifth, the
  share compared with `<=`, is held by the unit file alone (seven of ten): the graph file
  seeds no task at the share itself. Eleven controls, each an instrument broken on purpose
  (an empty goal map refused, seven seeds changed, the second learner's applying task given
  the requirement, the statement dropping a task that requires nothing, the new read's
  `WITH` emptying the dependencies it carries): each failed.
- **Found and not fixed.**
  - *The registry rule's wording does not say whether a key on an existing row is a new
    read.* "A new read is a new registry entry, never a section appended to an existing
    statement" (the statement file's header, `CLAUDE.md`). This PR adds one `OPTIONAL MATCH`
    to the tasks statement because the key belongs to the row that statement projects and a
    statement of its own would be joined back by task uid in Python. The wording is left as
    it is; whether it should name this case needs a decision.
  - *No page writes what a task requires.* The three doors above are API doors. Whether a
    task's form should offer it, or the vault or the DSL should write it, needs a decision.
  - *`TasksProgressService.check_prerequisites` reads the edge with no floor and no gate*
    (no route calls it). On the same seeds: the edge at confidence 0.5 blocks, the draft Ku
    blocks without being named, and a required step is reported missing by the step's uid.
    The plan's read and this one disagree on those three states.
  - *A goal's `required_knowledge` on the same statement has no Ku filter*: it reads the
    edge to any `:Entity` the gate admits, where the task's reads it to a `:Ku`.
  - *The goal → tasks door makes twelve "Progress check" tasks for a goal* beside its one
    learning task per required Ku (13 tasks returned for each of the two seeded goals).
  - *A task made with `prerequisite_task_uids` holds a `BLOCKED_BY` edge and the plan reads
    `DEPENDS_ON`*, so the plan offers it while the task it names is open. Already registered:
    [activity links, registered residuals § 6](../activity-links-registered-residuals.md#6-task-update-fields-and-the-dependency-edges),
    24. Nothing added.
  - *The goals planner's docstring says a standard context raises* (`get_advancing_goals_for_user`,
    "Raises RichContextRequiredError") *and its body uses the lenient accessors*, which
    answer an empty map.
  - *A reason names a uid where a title would read better*, as #1917 left it; the row now
    carries each required Ku's title.
  - *The comment lines inside a statement are sent with it and count toward the edge.* Of
    the tasks statement's 13,413 characters, 2,768 are `//` lines; of the learner-state
    statement's 3,192, 1,525. No statement is near the edge.

**Lesson:** a mutation run against the unit file alone says the unit seeds are complete, not
the graph's. All 18 changes to the read failed a unit test; run against the graph files
alone, five passed, and four of them were states the doors can write and the graph file did
not seed (a task waiting on a completed task, a task of the learner's own under a goal). Run
each tier's mutations against that tier alone before calling its seeds whole.

## The workload score counts what is left of today, measured (2026-12-24, #1919)

`main` was at `c847baf22`. Built between row 7 and row 8, on the ruling of 2026-12-24
([§ The rulings](#the-rulings)). One field is added, `pending_daily_habits`, written at both
depths: the class holds 148 fields and the same 47 staged marks. No statement changes: the
statement file is byte-equal, and both builds read the rows they read before.

- **The census.** The sum sat in two places, both on the class:
  `UserContext.calculate_current_workload` and `get_capacity_warnings`, which repeated it as
  `active_items` and printed "(N active items)". No third place in `core/`, `adapters/`, `ui/`
  or `services_bootstrap/` adds the three lists. The score has one writer, the builder's
  `_finalize_context`, which both builds call. Its readers are the ones in
  [§ Row 3, measured](#row-3-measured-2026-12-22-1899) (the second table) with row 4's
  `is_overwhelmed`: the schedule (rest at 0.9 or more, energy "low" above 0.7), the life-path
  Momentum's workload factor, the `/search` banner (0.8 and 1.0), the dashboard's and the
  summary's numbers, Askesis' two prompt lines and its alert line at 1.0, and the readers no
  route reaches (Askesis' state readers at 0.5, 0.7 and 0.8, `assess_goal_feasibility` at 0.8,
  the profile-hub stats). No threshold and no reader's text is changed but the banner's.
  Seven test files held the old sum and are re-seeded
  (`tests/unit/test_blocked_and_overwhelmed.py`, `test_search_response_enrichment.py` and
  `test_schedule_time_slot.py`; in `tests/integration/`,
  `test_habits_by_cadence_reach_their_readers.py`,
  `test_schedule_free_minutes_are_what_the_events_leave.py`,
  `test_rich_context_statement_equivalence.py` and
  `test_unified_user_context_query_methods.py`). The others named for the census pass
  under both rules, because their tasks are made at the door with no date and so are due
  the day they are made: `test_blocked_and_overwhelmed_reach_their_readers.py` now says so
  and holds it in its premise. As the orchestrator read it, with four differences. The live
  user it read at 1.0 is at 0.25 ("A figure corrected", below). The cadence graph file
  counted a weekends habit on its Wednesday. `SEARCH_MODELS.md` typed the warnings field
  `dict[str, Any]`, which the model has not been since it took `CapacityWarnings`. And no
  reply holds the class's fields: the dashboard, summary and health maps are built key by
  key (`tests/unit/services/test_context_view_keys.py` passes unedited) and no route returns
  the search response as JSON, so no reply gained a key and the renamed warning key
  (`active_items` to `items_left_today`, no alias) reaches no client: the banner reads the
  message alone.
- **The rule.** `UserContext.items_left_today()` is the one count, read by the score and by
  the warning (its count and its text). Each item counts one.

  | Kind | Counted | Edges, each seeded |
  |---|---|---|
  | Tasks | `today_task_uids` that are in `active_task_uids`, and `overdue_task_uids`; a task on both counts once | a task due today and completed or cancelled is not left (the due-today list holds it, the open list does not); a blocked task due today is left (blocked is an open status); a blocked task past its day is not (the overdue list holds draft, scheduled and active); a task scheduled today and due later is not (the list is by due date alone); an open task due later is not, however many there are |
  | Events | `today_event_uids` less `completed_event_uids` | a cancelled event is not in the list; one marked completed is not left; one whose time has passed and which nobody marked is |
  | Habits | `pending_daily_habits`: the habits of `daily_habits` that recur today in the user's zone and hold no completion today | below |

  The count is divided by `available_minutes_daily // 15`, never less than one item, and
  capped at 1.0, as before: a zero-minute day reads 1.0 with one item and 0.0 with none. The
  banner says "(4 items left today)" and "(1 item left today)".
- **How the habits left today are known, and held to the calendar.** No calendar read is
  added to either build. The calendar's own projection of a habit's days moved, whole, out of
  `CalendarService._generate_habit_occurrences` into one function beside the model,
  `core/models/habit/occurrence.py` (`occurrence_days`, and `recurs_on` for one day). The
  method keeps its signature and calls it, so the chips, `habit_items_for_day` and the
  populator read one definition. The populator asks it of the row both builds already read
  (`HabitAdherenceRow`): the pattern, the inception (`inception_day`: the start, else the
  creation) and the end date, then whether a completion among the row's window stamps fell
  on today in the zone (`habit_pending_on`). The window ends with the first instant after
  today, so a completion at 23:30 is among the stamps of a build at 23:45.
  The move changed no answer: 169,785 cases (each recurrence pattern and no pattern, seven
  creation instants, three starts, five end dates, 147 windows: 120 single days, 18 weeks,
  four months, a three-year and a seven-year range, two at `date.max` and one reversed) give
  157,264 occurrence dates and 139,755 single-day answers, one digest over all of them, equal
  on `c847baf22` and on the branch; the function called directly equals the method in every
  case; with the biweekly parity changed the digest differs (156,935 dates).
  `tests/unit/services/test_calendar_habit_occurrences.py` passes unedited.
  At the real doors, one learner per habit state, four instants in `America/Vancouver`
  (00:15, noon and 23:45 on a Wednesday, noon on the Saturday), both depths: the context's
  pending set equals `pending_habit_uids(CalendarService.habit_items_for_day(...))` among
  the daily habits in each of the 63 state-and-instant pairs asked (a state is not asked
  before the instant its completion is recorded), and each equals the verdict written
  beside the state.

  | Habit state | Left today |
  |---|---|
  | daily, never done; done yesterday at noon; done at 23:30 yesterday (a Wednesday in UTC) | yes |
  | daily, done today at 09:00; twice today; at 00:30 today; at 23:30 today, read at 23:45 (a Thursday in UTC) | no |
  | weekdays, on the Wednesday; weekends, on the Saturday | yes |
  | weekdays, on the Saturday; weekends, on the Wednesday | no |
  | daily, ended yesterday; daily, starts tomorrow | no |
  | daily, ends today; starts today; starts at 23:30 today (a Thursday in UTC) | yes |
  | paused; weekly; no recurrence stored | never a daily habit, so never counted |

- **The same seeds, before and after** (one learner each, made at the real doors, read at
  Wednesday noon at both depths, which agree on every row; a 60-minute day unless said;
  "before" is `c847baf22`'s own count and score for the seed, "after" the branch's, each
  asserted from a table written by hand).

  | Seed | Before: items, score | After: items, score |
  |---|---|---|
  | one task due today, open | 1, 0.25 | 1, 0.25 |
  | one task due today, completed; cancelled | 0, 0.0 | 0, 0.0 |
  | one task due three days ago, open | 1, 0.25 | 1, 0.25 |
  | one task due tomorrow | 1, 0.25 | 0, 0.0 |
  | one task blocked, due today | 1, 0.25 | 1, 0.25 |
  | one task blocked, past due | 1, 0.25 | 0, 0.0 |
  | one task scheduled today, due next week | 1, 0.25 | 0, 0.0 |
  | twenty tasks due next week | 20, 1.0 | 0, 0.0 |
  | twenty tasks scheduled next week, no due date | 20, 1.0 | 0, 0.0 |
  | one event today at 15:00; one from 08:00 to 09:00, unmarked | 1, 0.25 | 1, 0.25 |
  | one event today, completed | 1, 0.25 | 0, 0.0 |
  | one event today, cancelled; one tomorrow | 0, 0.0 | 0, 0.0 |
  | four daily habits, none done | 4, 1.0 | 4, 1.0 |
  | four daily habits, all done today | 4, 1.0 | 0, 0.0 |
  | a 300-minute day: 20 tasks due next week, 1 due today, 1 overdue, 1 completed today, 1 event, 2 daily habits of which 1 is done | 25, 1.0 | 4, 0.2 |
  | five tasks due today | 5, 1.0; "(5 active items)" | 5, 1.0; "(5 items left today)" |
  | five tasks due today and five due next week | 10, 1.0; "(10 active items)" | 5, 1.0; "(5 items left today)" |
  | a zero-minute day, one task due today | 1, 1.0; "(1 active items)" | 1, 1.0; "(1 item left today)" |
  | a 75-minute day, four tasks due today | 4, 0.8; "near … (4 active items)" | 4, 0.8; "near … (4 items left today)" |

  On the three rows that fall from 1.0 to 0.0 or 0.2 every reader's threshold is crossed at
  once: `is_overwhelmed` and the Askesis alert line go, the schedule stops leading with rest
  and its energy guess is "medium", the banner is gone, the Momentum's workload factor goes
  from 0.25 to 0.75 (0.65 on the mixed day). The dashboard was read at its door for three of
  the learners and the banner at `/search/results` for the learner with five tasks due
  today and five due later.
- **The door-made backlog stays counted.** The task door dates a task made with neither date
  to the day it is made, and an update may not clear both. So twenty tasks made with no date
  are twenty due today on the day they are made (1.0 before and after) and twenty overdue
  from the next day on (made three days ago: 1.0 before and after). Twenty the learner dated
  next week, by due date or by scheduled date, are 1.0 before and 0.0 after. What the ruling
  takes out of the score is the open task the learner dated later; a backlog nobody dated
  is overdue and is still counted.
- **The three live users** (the guarded build of both contexts through the driver alone,
  each with the user's own node for the day's minutes and the zone; from a worktree of
  `c847baf22` and from the branch; no service composed, the guard refused no statement;
  2026-12-24, 14:05 and 14:38 UTC, a Thursday in `America/Vancouver`).

  | User | Day, capacity | Before: open tasks + today's events + daily habits, score | After: tasks due today + overdue, events, habits pending, score | `is_overwhelmed`, banner |
  |---|---|---|---|---|
  | 0 | 300 minutes, 20 | 1 + 0 + 4, 0.25 | 0 + 1, 0, 4, 0.25 | False, none; before and after |
  | 1, 2 | 60 minutes, 4 | 0 + 0 + 0, 0.0 | 0, 0, 0, 0.0 | False, none; before and after |

  Both depths agree for each. No threshold is crossed and no page shows a new number: the
  one open task is overdue, there is no event today, and none of the four daily habits
  (no start or end date) is done today. The first difference a live user will see: each
  habit done today takes 0.05 off user 0's score until the next day.
- **A figure corrected.** [§ Momentum](#momentum-mastering-knowledge-never-lowers-it-measured-2026-12-24-1916)
  said one live user's Momentum was 0.15 at "a workload score of 1.0". That tool built the
  context for a stand-in user, so the day was the default 60 minutes and five items filled
  it. Read with the user's own node (a 300-minute day) on `c847baf22`: a score of 0.25 and a
  Momentum of 0.275; the stand-in reproduces 1.0 and 0.15 in the same run. The sentence is
  corrected there. The ledger's other live figures that turn on the day's minutes or the
  zone were re-read against this run and hold: rows 3, 4 and 4a give that user 300 minutes
  and 0.25 (0.05 before row 3) and the others 60 and 0.0; row 4b's plan (205 minutes,
  utilization 0.683) is over 300; row 5 names the zone the three share. The remaining live
  entries compare two trees through one tool, or count nodes and edges, and do not turn on
  either.
- **The cost to each build.** No statement text changed
  (`git diff origin/main -- adapters/persistence/neo4j/user_context_queries.py` is empty), so
  no plan is re-made and no read is added. The populator's sort does more per daily habit:
  four daily habits with thirty stamps each take 0.08 ms (0.001 ms on `c847baf22`), a hundred
  2.1 ms (0.012), five hundred 10.6 ms (0.061). The count itself, for 200 open tasks and 20
  events, takes 0.005 ms (0.0005). The live user with the most daily habits holds four..
- **The tests.** `tests/unit/test_workload_counts_what_is_left_of_today.py` (123): the count's
  table, the score's, the warning's key and text, the populator's states, zones and order.
  `tests/unit/models/test_habit_occurrence.py` (17): each pattern over one week, the stored
  string and the enum, the inception and the end. `tests/integration/test_workload_counts_what_is_left_of_today.py`
  (93): the seeds above at the real doors at both depths, the calendar comparison, the late
  completion, the warning payloads, the dashboard and the search banner. Red on `c847baf22`
  (a detached worktree, the files copied in): 97 of the 123 fail (the 26 that pass are
  capacity rows whose tasks are all due today, equal under both rules); the occurrence file
  cannot be collected; 87 of the 93 fail (the six are the premises and the dashboard's row
  of five tasks due today). Of the edited files, 2 of 55, 4 of 48 and 2 of 24 unit tests
  fail there, and 14 of 88, 4 of 13, 2 of 11, 1 of 4 and 2 of 12 graph tests.
- **Mutations and controls.** 47 one-line changes (25 to the count, the score and the
  warning, 14 to the populator's rule, 8 to the projection), the file restored after each,
  also on SIGTERM and SIGINT. Against the unit files 45 failed a test at first. One named a
  missing seed (the inception read on the UTC day: a habit starting at 23:30 today, now
  seeded in both tiers, and it fails). One is equivalent: `recurs_on` asking the projection
  for the day and the day after still tests membership of the one day. The 35 that change
  what a door answers were then run against the graph file alone: 34 failed, and the 35th
  (the warning counting the old sum) named a missing seed (five tasks due today beside five
  due later, read at the banner's door), now added, and it fails. Five controls, each an
  instrument broken on purpose (the context's rule ignoring completions, so the calendar
  comparison must fail; a completion seeded a day early; a seeded task left open; a wrong
  expectation in the table; the module's zone set to UTC): each failed. The differential's
  control is above.
- **Found and not fixed.**
  - *A blocked task past its day is in no count.* `overdue_task_uids` holds draft, scheduled
    and active tasks, so the seeded blocked task due three days ago reads 0 items; due today
    it reads 1. Whether the overdue list should hold a blocked task needs a decision (it
    changes the list for its other readers).
  - *A task scheduled today and due later is not counted*: `today_task_uids` is by due date
    alone. The seeded task scheduled for the Wednesday and due the week after reads 0 items.
  - *A backlog nobody dated is overdue from its second day* (above), by the door's rule.
  - *An event whose time has passed stays counted until midnight unless it is marked
    completed*, as ruled; nothing marks one.
  - *Adherence's cadence test and the calendar's projection are two definitions.*
    `_on_cadence` (`core/models/habit/adherence.py`) names weekdays and weekends and answers
    yes for every other pattern on every day. Against `recurs_on` for a habit begun earlier
    with no end, over 731 days: equal on every day for daily, weekdays and weekends; unequal
    on 626 days for weekly, 679 for biweekly, 707 for monthly, 723 for quarterly, 729 for
    yearly and on all 731 for a one-time, a custom and an unstored pattern. Adherence takes
    its expected count from elsewhere, so this is a difference in what "on cadence" means,
    measured and not merged.
  - *A paused daily habit is on the calendar's pending list and in no context list*: the
    calendar reads active and paused habits, the context's `daily_habits` only active ones.
    The comparison above is among `daily_habits`.
  - *`Habit.should_do_today` is a third answer to "due today"* (active, and an interval
    since the last completion from the weekly target), read by four sites of the habits
    planner. Not measured against the calendar here.

**Lesson:** a live figure is read through whatever user the tool built the context for. The
score divides by a preference on the User node, and a tool that builds for a stand-in reads
the default day, so its 1.0 was the instrument's and the user's own was 0.25. A live tool
reads the node the door reads, and prints the divisor beside the figure.

## Row 6b, measured (2026-12-24, #1920)

`main` was at `77543c977`. No field is added or re-typed: the class holds 148 fields and the
same 47 staged marks, and `decisions_against_principles` has its writer. `principle_conflicts`
stays staged (it is about two principles in tension, a different fact).

- **The census.** Before this row `CONFLICTS_WITH_PRINCIPLE` reached one pair of ends in the
  registry, principle to principle (`conflicting_principles`), and nothing wrote it from a
  choice: no door, no form, no file field, no DSL sink. One statement already read it from a
  choice, the choice signals' conflict count (`_CHOICE_CONFLICT_COUNT_QUERY`), which was
  therefore always 0 ([registered residual 17](../activity-links-registered-residuals.md)). The
  count's field had two readers, both at the rich depth: the sidebar's Principles dot
  (`principles_status_args`) and the life-path alignment's choice term
  (`LifePathIntelligence._calculate_principle_alignment`). No reader took one pair of ends for
  the other: every read of the type names the kind at both ends. The informing link,
  `INFORMS_CHOICE` from a principle, had five writers and no page control: `POST /api/choices/link-principle`,
  `POST /api/principles/link` (`link_type=choice`), a choice file's
  `connections.informing_principles`, a principle file's `connections.informs_choice` and an
  Edge file. Choice create and update carry no principle field, the DSL drops
  `@context(choice) @link(principle:…)`, and a template spawn writes no principle link: each is
  unable to reach the state, as before.
- **The edge, and its two pairs of ends.** One name holds both facts, kept apart by the kind at
  each end, the way `INFORMS_CHOICE` already holds a principle's and a habit's. The registry
  declares the choice's view (`principles_gone_against`, outgoing, to a Principle, headed
  "Principles this choice went against") and the principle's (`choices_gone_against`, incoming,
  from a Choice, headed "Choices that went against this principle") beside the principle's own
  `conflicting_principles`. A keyed read returns its kind only: on a seed with a principle that a
  choice went against, that another choice is informed by, and that a second principle is in
  tension with, `choices_gone_against`, `informed_choices` and `conflicting_principles` each
  answer the one uid that is theirs, and the principle's page lists the two choice lists apart
  and no principle. ADR-090's invariant (`tests/unit/test_activity_link_invariant.py`: a link
  between two Activities is declared at both ends and headed on both pages) holds with the new
  pair; the graph contract is regenerated.
- **The rule, held by the write.** A choice and a principle hold one of the two links at most.
  `RelationshipName.replaces_reverse()` names the pair (each type replaces the other, running
  the opposite way between the same two nodes), and the statement that merges an edge of either
  type deletes the other in the same statement (`build_reverse_delete`). Three statements write
  the types and each carries it: the guarded link write every door goes through
  (`build_guarded_link_query`), the vault's frontmatter template
  (`build_relationship_template`) and the Edge-file write (`ingest_edge`). Three more can write
  any registered type and carry it too, though no caller hands them either type: a backend's
  `create_relationship`, the batch statement behind `create_relationships_batch`
  (`BatchCypherBuilder.build_relationship_create_query`) and
  `create_relationship_with_properties`, which takes a registry key and an edge's properties.
  Those six are every statement in the persistence layer that merges an edge of a type it is
  handed and can be handed either link. The others that merge such an edge cannot: a
  hierarchy statement merges its config's parent and child types, a user edge starts at a
  `:User` node, the lateral service refuses a type with no lateral spec, and the semantic
  writer merges the edge its predicate names, where none of the 81 predicates names either
  type. One unit test reads the layer for the shape and fails on a statement it does not
  know (`test_every_statement_that_merges_an_edge_of_a_type_it_is_handed_is_accounted_for`).
  The rule is by edge type, so a habit's or a PathStep's informing link and a principle's conflict with a principle
  carry the delete too; it finds nothing there, because no pair of those kinds holds the
  reverse type.
- **One lock order.** The two links are written from both ends (the choice is the anchor at its
  own doors, the principle at its door), so two writers of one pair took the two node locks in
  opposite orders. Each of the six statements now opens with `build_uid_ordered_lock`
  (`adapters/persistence/neo4j/endpoint_queries.py`): it takes the write lock of every node the
  statement touches (the anchor and its far ends; a file and every target its replacing fields
  name, for the whole batch; an Edge file's two ends) in ascending uid order, before the
  statement's first read. Measured on explicit transactions, which nothing sends again, 40
  rounds of two statements at once on one pair, each round starting from one of the two links:

  | The two statements | Ended by a deadlock, of 80 | Rounds ending with both links |
  |---|---|---|
  | the choice's door (against) and the principle's door (informs), both with the ordered lock | 0 | 0 |
  | the choice's door (against) and the choice's door (informed), both with it | 0 | 0 |
  | the first pair with the ordered lock taken out of both | 25 (15 and 29 in two earlier runs) | 0 |
  | the choice's door and a choice file's link statement, with the lock, and without | 0 and 0 | 0 |

  The same server showed that a transaction which merged an edge holds both its nodes' write
  locks until it commits (a second transaction setting a property on either end waited; with a
  holder that only read, it did not), which is why the unordered pair deadlocks. Through the
  real doors, 25 rounds of the principle's door marking informed and the choice's door marking
  against on one pair: every round answers 200 twice and ends with exactly one edge, and no
  statement was sent again (the test collects the app driver's resend of an auto-commit
  statement and the Neo4j driver's retry of a managed transaction, and requires none). With the
  ordered lock taken out of the guarded write, the same test fails: the driver retried 17 of
  the 50 statements, and every round still ended with one edge, so the retry hides the deadlock
  and the test does not lean on it. The ordered lock in the vault's template and in the
  Edge-file statement is held by the statement's text alone (unit): no real-graph test fails
  without it, and the probe found no deadlock without it in 80 rounds. The same is true of the
  lock in a backend's three generic statements, which no caller reaches with these types.
- **The doors.** `POST /api/choices/{uid}/principles` takes `principle_uid` and `relation`
  (`informed_by` or `went_against`, `ChoicePrincipleRelation`) and writes the one edge;
  `POST /api/choices/{uid}/principles/unlink` takes `principle_uid` and removes whichever of the
  two links the pair holds (a pair with none changes nothing, and a habit's informing link is
  left alone). Both are `methods=["POST"]` and CSRF-guarded like their neighbours, read the body
  with `parse_body` (the page posts a form; a JSON client is read by the same validator), answer
  the re-rendered detail content to an HTMX caller and JSON otherwise, and publish no new event.
  A choice that is not the caller's, or is missing, is not found. A principle that is not the
  caller's own is not found and nothing is written, with one answer for the four cases (another
  learner's principle, a principle template, a uid naming another kind of thing, a uid naming
  nothing): the door asks whose the principle is, as `link-principle` does, and the service
  that writes the edge admits its far end again, the same guard the JSON door's write passes.
  The door's own question is not a repeat of the guard's: the guard admits a published far end
  nobody owns, which is how shared content is linked, and a principle is never shared. A
  `:Principle` node nobody owns is a node no read can read (its `user_uid` is absent); both
  doors answer the 500 that read answers and write nothing, where the guard alone linked it
  (one case, each list). A list word outside the two, a blank or missing word, and a blank or missing
  uid are each a 400. GET is a 405, a request without the CSRF token a 403, a signed-out one a
  401. **Why they stand beside `POST /api/choices/link-principle`:** that door is the JSON link
  door the link-route factory builds for each domain; its body names both uids, it writes the
  informing link only, it answers a JSON envelope, and no page calls it. The page's doors name
  the choice in the path, take the list as a word, remove as well as add, and answer the page.
  The first now does nothing the second cannot; whether to retire it is filed, not decided
  here.
- **Every writer of either link, each on a pair that held the opposite link first.** Fourteen
  cases, each ending with exactly the edge it wrote: the page's door (both lists),
  `POST /api/choices/link-principle`, `POST /api/principles/link`, a choice file, a principle
  file, an Edge file of each type, a backend's `create_relationship` and
  `create_relationships_batch` with each type, and the choice's relationship service's
  `create_relationship_with_properties` with each of the two keys. With the delete taken out of one statement, the
  cases of that statement fail and no other. The registry's two views of
  `CONFLICTS_WITH_PRINCIPLE` on a principle stand with the principle's first: a backend's
  generic write checks a type against the first view of it, so it writes a conflict between
  two principles and refuses the type from a principle to a choice, as on `main` (one case,
  through the backend).
- **The vault.** (As this row left it; #1932 gave the choice's file its key and ended the flip.)
  No file field marks a choice: `connections.conflicts_with_principle`,
  `connections.went_against` and `connections.principles_gone_against` are each refused by the
  sync, as on `main`. The latest write wins at every door, the vault included, and nothing is
  merged. **The flip, measured:** a choice file names a principle under
  `connections.informing_principles` and is synced (the pair holds the informing link); the
  owner marks the choice against that principle in the app (the mark alone); a sync of the
  unchanged file reads nothing and leaves the mark; an edit to the file's body, with the line
  still there, and a sync write the line again and the mark is gone. A file that drops the line
  leaves a mark alone.
- **The page.** The choice's detail page has one "Principles" section after the outcome: two
  lists, "Informed by" and "Went against", each row the principle's title as a link and a
  Remove button named for its principle and list; each list's accessible name is the heading
  the registry gives the view, so the page test that walks every registry pair
  (`tests/integration/routes/test_activity_page_links.py`) finds the link under it as on any
  other page; an empty list says so ("No principle informs
  this choice yet.", "This choice goes against none of your principles."); below, one form with
  a labelled picker of the owner's principles, a labelled select for the list and "Add
  principle", and the line "A principle is in one list at a time: adding it to the other list
  moves it." The form is shown whatever the owner holds, as the goal page's habit form is; a
  learner with no principle finds nothing in the picker. The section is built from the rows the
  page already fetched for its Connections block, which no longer repeats the two headings: a
  far end is listed when it is the owner's own (another learner's principle at the end of an
  edge written past the doors was listed nowhere before and is listed nowhere now, and the
  unlink door still removes the edge), and a habit or a template at the far end of the same
  type stays in Connections. The principle's page lists "Choices that went against this
  principle" through the registry, with no control. Looked at in screenshots of a seeded
  learner on a throwaway graph at 375 and 1440 pixels (both lists empty, each alone, both
  filled, a learner with no principle, the principle's page; light, and dark for the filled
  state): no horizontal overflow, every control inside the viewport, each button and field 44
  pixels high at 375, and Tab reaches each row's link and Remove button, then the picker, the
  select and the button, in that order. Each control swaps the section alone (`hx-select` takes
  it out of the door's answer, the whole detail view), so text typed into another form of the
  page stays: in a browser over the dumped page, with the request answered in the page, the
  text typed into the add-option form was still there after "Add principle" and after Remove,
  and was gone with the controls set to swap the whole view.
- **The picker inside a form.** htmx hands a form's `hx-swap`, `hx-select` and
  `hx-disabled-elt` down to the picker's search request. Measured in the same browser, typing
  into the picker with real key events: with the form's `hx-disabled-elt="find
  button[type=submit]"` inherited, htmx 1.9.10 throws before the search is sent ("Cannot read
  properties of null": the `find` is resolved from the search box and finds nothing), and no
  result is ever listed; without that attribute, an inherited `hx-select` empties the list and
  an inherited `hx-swap="outerHTML"` replaces the list with the bare rows, where a click picks
  nothing. The goal page's "Link a habit" form on `77543c977` has the first shape: rendered
  from that markup into the same page, its picker sent no search and threw the same error, so
  a habit could not be picked there. The picker's root now carries `hx-disinherit="*"`: its
  search takes nothing from the form around it. With it, on both forms, the search is sent,
  the row is listed, a click sets the hidden uid, and the choice's form posts it and swaps its
  section.
- **The count.** `principle_choice_outcomes` gains one key, `choices_against_a_principle`: the
  user's choices, decided or not, that hold the edge to a principle the user owns, whatever
  that principle's status; a choice against two principles counts once, and an edge to another
  learner's principle is not counted. The statement is 1,612 characters (1,442 before); the
  largest of the ten is unchanged at 13,413, and the plan-cache guard and the statement
  equivalence pass before and after (15 and 11). The standard build leaves the count 0, as it
  leaves the aligned one. **A mark moves both counts:** marking a principle that informed the
  choice removes that link, so the aligned count can fall by one as this one rises, and a move
  back does the reverse. **The conflict count reads a different set**, unchanged: choices
  created in the last thirty days that hold the edge to any principle, the user's own or not.
  On the seed below it reads 6 where the context's count is 5.
- **Each reader, before and after.** The seeded learner owns eight choices: one with no
  principle, one informed, three that went against one principle (one of them decided), one
  against two, one informed by one principle and against another, one against a principle
  archived since, and one with an edge to another learner's principle written past the doors.

  | Reader | Depth | Before | After |
  |---|---|---|---|
  | `decisions_against_principles` | rich | 0, whatever the graph holds | 5; `decisions_aligned_with_principles` 2, the integration score 2 of 8 |
  | The same, standard build | standard | 0 | 0 |
  | The sidebar's Principles dot (`GET /api/sidebar/badges`) | rich | green on (2, 0) | red on (2, 5): more against than aligned. Yellow when aligned is at least the against count and under twice it |
  | The Insights card "Am I living toward my life path?" (`GET /insights/hub/alignment`), Principles | rich | 0.625 by the formula (0.40 × 2/2 + 0.15 + 0.30 × 2/8) | 34% (0.40 × 2/7 + 0.15 + 0.30 × 2/8) |
  | The choice signals' conflict count (`get_zpd_behavioral_signals`, which the ZPD reads in the FULL tier: 5% off the choices term per conflict, to 25%) | its own statement | 0: no door wrote the edge | 6 |

  **A first mark, for a learner with one principle, one choice and no informing link:** the dot
  is green and the Principles figure 35% before; after the one mark the counts are (0, 1), the
  dot is red and the figure is 15%. Moved to "Informed by" the counts are (1, 0) and the dot is
  green again. The formulas are as they were; this row gives them their second input.
- **The three live users** (read-only, the guard installed first, no service composed, each
  context built with the user's own node; read on `77543c977` and on the branch, 0 statements
  refused). The graph holds no `CONFLICTS_WITH_PRINCIPLE` edge and no `INFORMS_CHOICE` edge at
  all. User 0 owns eight choices and one principle: both counts 0, the dot green, the Principles
  figure 0.35, on both trees. Users 1 and 2 own neither: 0.5 on both. Nothing a live user sees
  moves until a mark is made. By the formula, user 0's first mark turns the dot red and takes
  the figure from 35% to 15%.
- **Tests.** `tests/integration/routes/test_choice_against_principle_doors.py` (53: the doors
  and their refusals, a principle nobody owns, the service's own admission, the fourteen
  writers, two principles in tension through the backend, the file keys, the flip, the two
  concurrent tests, the pages, the count and its readers),
  `tests/unit/test_choice_principle_one_link.py` (31: the pair, the lock clause, each
  statement's text, the census of statements that merge an edge of a type they are handed,
  the registry's first view of the type, the semantic writer's names),
  `tests/unit/ui/test_choice_principles_section.py` (10: the section) and one case in
  `tests/unit/test_entity_picker.py` (the root stops inheritance). On `77543c977`: 39 of the
  first 42 integration cases fail (the three file-key cases pass there too), the two unit
  files do not import, and the edited cases in four older files fail (seven unit, three in the
  statement equivalence). The cases added in review failed on the head they were written
  against: five integration and seven unit in the second round (a backend's generic writes
  left both links, and a conflict between two principles was refused), four integration and
  five unit in the third (the keyed write left both links, and the door linked a principle
  nobody owns).
  52 one-line mutations of the rule, the statements, the registry, the count, the doors, the
  page and the picker are each failed by a test, 41 by the unit files and 11 by the
  integration file. Twenty-one of them were also run against the integration file alone:
  sixteen are failed by it, and the five ordered locks outside the guarded write (the vault's
  template, the Edge file, a backend's three statements) are not, as said above. Two mutations
  first survived because they changed nothing (rewritten). One survived because the door asked
  whose the principle is before a service that admits it again, and no case told the two
  apart; the door's question was taken out, and review found the case only it refuses, a
  principle nobody owns. It is back, with that case.
- **Found, not fixed.**
  1. A whole sync of a choice's file and a link written to that choice at the same moment can
     deadlock in the sync's node upsert, a statement of its own in an explicit transaction that
     nothing sends again: the sync reports the batch as failed and the next sync writes it.
     Measured on explicit transactions, the node upsert against `main`'s link statement: 11 and
     32 of 80 statements in two runs; against this row's: 12, 18 and 23 of 80. The victim was
     the node upsert each time it was read. It is the upsert's, not the link's, and older than
     this row; the concurrent vault test here runs the link statement, not a whole sync.
  2. The flip above: a file cannot tell a line its author just wrote from one it merely still
     holds. The tracker's `authored_edges` fingerprint could. (Fixed in #1932, with that
     fingerprint: [§ What a choice file can say, measured](#what-a-choice-file-can-say-measured-2026-12-28-1932).)
  3. No file field marks a choice as going against a principle. (`connections.went_against` does,
     since #1932.)
  4. `POST /api/choices/link-principle` and the page's door now write the same edge.
  5. A picker's search box had a placeholder and no accessible name. The picker takes one since
     this row (`aria_label`); the choice's form and the goal page's habit form pass it. The
     task page's picker and the add-relationship modal's were not looked at for a name. What
     their forms hand down was looked at (a correction: this entry said it was not), measured
     in #1920's review, after its last round: headless Chrome with real key events, each form
     once as the source renders it and once with `hx-disinherit` taken off the picker's root
     (`main`'s markup before #1920).

     | Form | What the form hands down | Before (`main`'s markup) | As rendered now |
     |---|---|---|---|
     | goal page, "Link a habit" | `hx-disabled-elt="find button[type=submit]"` | htmx threw and no search was sent | searches, lists and picks |
     | task page, "Add dependency" | `hx-swap="outerHTML"` | the search replaced the list with bare rows and nothing could be picked | works |
     | add-relationship modal | `hx-swap="none"` | the search was sent and the list stayed empty | works |
     | task create form | no hx attribute on the form | worked | unchanged |
  6. The picker keeps its hidden uid when the search text is edited after a pick, so a form
     posts the principle picked first, whatever the box then shows; here that can move a
     principle from one list to the other, which the section then shows. It is the shared
     picker's (`entityPicker` in `static/js/skuel.js`), on every form that uses it, and some
     of those are edit forms that open with a stored link in the box: clearing the uid on a
     keystroke there would unlink on save, so the change is a decision about every form.
  7. The unlink door removes the informing link and the mark in two statements. Each is
     idempotent and either order of a concurrent write is a serial one; one statement would
     also answer once for both.
  8. A backend's generic write checks a type against the first view of it on the source's
     config and does not read the view's direction (`get_relationship_metadata`), so the order
     of two views of one type decides what it accepts, and a type declared incoming is accepted
     outgoing. Older than this row; held here by the order of the principle's two views and a
     test.
  9. The link-edge guard admits a published far end nobody owns at every door, the ones whose
     far end is always a learner's own (a habit, a principle, a choice, a task) included. Such
     a node is one no read can read, and a door that asks whose its far end is refuses it
     before the guard; a `LinkFarEnd` that said its kind is always owned would refuse it in
     the write.
  10. A batch (`create_relationships_batch`) naming one pair under both link types ends with
      one link, but which one follows the order of the type groups, not of the entries. No
      caller hands the batch either type. Measured in #1920's review, after its last round.
  11. Two mutations of the choice's Principles section sent before the first answers can leave
      a removed principle shown until reload: htmx fixes a request's target when it is sent.
      The page's option controls behave the same. Measured in #1920's review, after its last
      round.
  12. The add-relationship modal's forms carry
      `hx-on::after-request="if (event.detail.successful) this.reset()"`, and the picker's own
      search is a successful request that reaches the form, so the text typed into the search
      box is cleared after every search. Older than #1920. Measured in #1920's review, after
      its last round.
  13. The docstring of `link_choice_principle` (`adapters/inbound/choices_api.py`) said a
      principle nobody owns answers 404. The door answers 500: the node is one no read can
      read, not an absent one. The docstring is corrected in #1921, which edits that file.
- **Lesson:** two links that exclude each other are one statement at every writer, and the
  writers are found by the statement's shape, not by who calls it today: three were found in
  review, one at a time, before the layer was read for the shape. A statement reached from
  both ends needs its locks in one order before it reads. The driver's
  retry made every unordered round end correctly, so only a test that counts what was sent
  again, with the lock taken out once on purpose, shows the difference.

## The choice review log, measured (2026-12-24, #1921)

`main` was at `86bdfa38e`. Built between row 7 and row 8, on the ruling of 2026-12-24
([§ The rulings](#the-rulings)) and his words of 2026-12-23 on what "Reviewed" means. One model
field is added, `Choice.reviews`. No context field is added and no statement changes: the class
holds 148 fields and the same 47 staged marks, and nothing under
`adapters/persistence/neo4j/` is edited.

- **The census.** `Choice` held no review field. Its options are the precedent: a tuple of
  frozen dataclasses, stored by the mapper's own writer as one JSON string and read back by
  the mapper, appended to by `ChoicesCoreService` under `rewrite_under_lock`. The other
  precedent, a principle's reflection as a node of its own, is ruled out here; against it the
  list gives up three things: a review has no uid (so nothing links to one, and removing one
  would name it by its stored instant), no search reaches one, and every read of the choice
  carries the whole log. `calculate_choice_metrics`
  (`core/services/analytics/analytics_metrics_service.py`) computes the Choices figures; the
  report and the download print every key it answers, so one key is the tile's figure, the
  report's line and the download's line. Four tests held the figure's absence (one unit case,
  the empty-metrics equality, two tile equalities at the door). As the orchestrator read it,
  with two additions measured before anything was built, on a choice born of a file: the node
  holds no `options` key until an app door writes one, and a file that names `options:`
  replaces options added in the app (below).
- **Storage.** `Choice.reviews: tuple[ChoiceReview, ...]`, and
  `ChoiceReview(reviewed_at: datetime, note: str)` in `core/models/choice/choice_review.py`. No
  mapper change: the writer that stores `options` stores the log as one JSON string, in the
  order added; a choice is born with an empty list (`[]`) and a node with no `reviews` key
  reads as no review, which is every live choice today. Through the mapper and back, equal: a
  newline, a quote, a backslash, a pipe, an emoji, leading spaces, markup, an ampersand, 1,000
  four-byte characters, and a full log of the longest notes. The stored-value census and the
  undeclared-key census are clean on a seeded choice with reviews, in memory and in the graph
  (the integration tier's own census runs after each of the 50 door tests). A stored log that
  is not JSON, an item that is a bare string, an item with no instant, an item with no note
  and an instant that does not read are each named by `unreadable_fields`. The instant is the process's UTC now, stored
  with no zone, as the node's other stamps are. `Choice` holds 20 fields of its own.
- **The limits** are one definition, `ChoiceReviewLimits` (`core/constants.py`): a note of 1
  to 1,000 characters after trimming, and 100 reviews a choice. The request model, the service
  and the textarea's `maxlength` read it. A line break counts one character however the
  client sent it (a browser sends two).
- **The door.** `POST /api/choices/{uid}/reviews` (`ChoiceReviewRequest`: `note`), on a choice
  in any state: a new one, a decided one, a closed, an archived and a cancelled one are each
  seeded. In order: not
  signed in is a 401, no CSRF token a 403, GET and HEAD a 405, a choice that is not the
  caller's a 404 identical to a uid that names nothing and asked before the body is read, a
  body the model refuses a 400, a full log a 400 that says so ("This choice holds 100 reviews,
  the most one choice keeps."). The 400s, each seeded as JSON and as the page's form where a
  form can send it: no `note`, an empty one, spaces and line breaks only, a null, 1,001
  characters, a number, a list, a NUL character, a lone surrogate, a body that is not JSON. Kept whole: 1,000
  ASCII, two-byte and four-byte characters, by JSON and by form. A lone surrogate never reaches
  the graph: JSON refuses it (Pydantic), and a form's percent-encoded one arrives as U+FFFD
  three times, which is stored and shown. The answer is `answer()`'s: the detail view to htmx,
  the choice with its log to a JSON client.
- **The append is decided by the write.** `ChoicesCoreService.add_review` hands
  `rewrite_under_lock` a plan that reads the locked choice, refuses when it already holds 100,
  and names one field, the log with the review added. Nothing else on the node changes but
  `updated_at`: status, decision and outcome are as they were. Two reviews added at once
  through the door: 25 rounds in the test, each ending with both; 100 rounds in a probe, none
  lost. The control writes the same pair the old way (read, append, write back, no lock
  between): it lost a review in 100 of 100 rounds. Two adds at the last place (99 held, two at
  once), 25 rounds: one answers 200, the other the 400 above, and the choice holds 100; with
  the count read before the lock, that test fails. A review added while the choice is being
  decided: both land, five rounds.
- **The order.** Newest first by the stored instant. Two reviews holding one instant show the
  one added later first (the list is kept in the order added, and the sort is stable over it
  reversed).
- **The event and the text.** The append publishes the existing `ChoiceUpdated`, naming the
  field (`{"reviews": "Added a review"}`) and no text; its subscriber drops the cached context.
  A refused add publishes nothing. The note is in no event, no log line and no refusal: one
  test adds, is refused at the cap, for length, for a NUL and for a choice that is not the
  caller's, each with a marker string as the note, with the root logger opened to DEBUG and the Neo4j
  driver's held where the app pins it, and finds the marker in none of them. The request model hides its input in
  Pydantic's refusal text (`hide_input_in_errors`).
- **Every other writer of the node.**

  | Writer | What it does with the log | Held by |
  |---|---|---|
  | create door (`POST /api/choices/create`) | born `[]`, whatever the body names (`reviews` is no field of the create request) | a body naming `reviews` |
  | update door (`POST /api/choices/update`) | `ChoiceUpdateRequest` holds no `reviews`, so the intent's changes never name it: a body of `{"reviews": []}` or `{"reviews": null}` alone is a 400 ("No updates provided") and with a title beside it writes the title | four bodies, the node read after each |
  | options (add, remove), decide, outcome, the two inline field doors (status: close, reopen, archive; priority), a principle linked and unlinked | each a patch of its own fields | thirteen posts walked on one choice, the stored log read after each |
  | a PathStep engagement's spawn from a template | the create statement: born `[]`, and takes a review | seeded |
  | the vault: a file naming `reviews:` | refused whole (below) | three doors, three spellings |
  | the vault: a file edited or unedited | the node write merges the keys the file names, so the log stays | the file edited after the log is written |
  | the vault: the file deleted | the choice is deleted, and the log with it | two doors |
  | scripts under `scripts/` | none names `reviews`. Four closed migrations read every property by value: the three uid renames patch a value that names a uid the run renames (none is left outside the grammar), and the UTC instants one refuses to census while its record is applied | read, not run |

- **The vault.** Measured first on `options`, the list an app door already wrote: a sync of the
  choice's file, unedited, with its body edited, with a frontmatter line added, and forced,
  each leaves two options added in the app; a file that names `options:` replaces them. The
  node write merges the keys a file names. So a file naming `reviews:` would replace the log,
  and an empty `reviews:` line would clear it. A choice file that names the key (a list, an
  empty list, a bare line) is refused whole at `validate_entity_data`, before anything of it is
  written, at each of the three doors (the directory sync, the single file, the reconciler),
  with one reason: "'reviews' is not a line a file can hold: a choice's reviews are added on
  the choice's page. Remove the line". The preview lists the file as ignored with the same
  reason, and the dry-run validator (`validate_file`) reports it too. A file already synced
  that gains the line changes nothing on its choice (a new description beside it is not
  written either), and with the line gone the description lands and the log is still the
  app's. The rule is one table, `APP_WRITTEN_FIELDS`
  (`core/services/ingestion/vault_policy.py`). A choice born of a file holds its reviews in the
  graph alone: no sync writes them into the file, and deleting the file deletes the choice and
  its reviews with it. (Ruled 2026-12-28 to stay so for now; how a file could hold them is
  [a case file](../choice-reviews-from-a-file.md).)
- **The page.** A "Reviews" section after "Principles" on the choice's page: the five newest,
  each its day in the reader's zone (as text; the page's other dates are text too) over its
  note with line breaks kept; the rest behind "Show N earlier reviews" (a `<details>`; "Show 1
  earlier review" for one); "No review yet." when there is none. Under it a textarea labelled
  "Add a review" (`maxlength` 1000, `required`), its helper line tied to it by
  `aria-describedby` ("Dated today. A review cannot be edited or removed."), and one button,
  "Add review". The form posts the door and swaps its own section alone (`hx-select`). The
  textarea is kept by htmx across a swap of anything around it (`hx-preserve`, by its id, which
  names the choice and how many reviews it holds), so a note being typed outlives another
  control's swap of the whole view and the box comes back empty once the log has grown. A note is
  rendered as text: `<script>`, `<b>` and `&` are seeded and come out escaped. Looked at in
  headless Chrome on pages rendered by the app over a throwaway container graph, at 375 and
  1440 pixels, in five states (no review; one; a 1,000-character note beside a 520-character
  one with a 300-character unbroken run; eight; a full log of 100): no page overflows its
  width, no note is wider than its box, every control sits inside the viewport, the button is
  44 pixels high at 375, and Tab reaches the fold, the textarea and the button in that order.
  With real key events on the one-review page at 375: a note typed and the button pressed
  sends one POST holding the note, the section is swapped, the textarea is empty and text typed
  into the add-option form is still there (the control, the same form swapping the whole view,
  loses it); a refused add leaves the note in the textarea and shows the door's toast; the
  button pressed with nothing typed sends nothing. A note typed and not sent, then the
  add-option form sent: the view is swapped whole and the note is still in the box, and the
  button of the new form sends it (the control, the answer without `hx-preserve`, loses it).
  The box takes 1,000 UTF-16 units, the browser's count: 1,200 letters inserted leave 1,000,
  and 600 four-byte characters leave 500, half of what the door takes. The 30 screenshots
  (each state at both widths as a whole page and with the section in view, the two folded
  states unfolded as well, the eight-review state in dark) are untracked tool output.
- **The tile.** `reviewed_count`: the choices the learner owns that hold a review whose
  instant falls on a day of the period in the learner's zone, each counted once. It is counted
  over every choice owned, whatever the choice's own dates or status, so it is not a part of
  "Total Choices" and can exceed it. The page shows it as "Reviewed" beside "Total Choices",
  the report and the download as "Reviewed Count"; the weekly life summary answers the key
  too. The seeds, made at the real doors with the clock moved to each minute, in the app's
  default zone (`America/Vancouver`), each count derived by hand in the test:

  | The reviewer's choices, all made before both weeks | Reviewed at (zone time) | This week (Mon 2027-01-04 on) | Last week |
  |---|---|---|---|
  | twice | Tuesday 09:00 and 15:00 | once | no |
  | before both | 39 days before that Wednesday | no | no |
  | Sunday 23:30 | 2027-01-03 23:30 (a Monday in UTC) | no | once |
  | Monday 00:30 | 2027-01-04 00:30 | once | no |
  | last Monday 00:30 | 2026-12-28 00:30 | no | once |
  | the Sunday before, 23:30 | 2026-12-27 23:30 (a day of last week in UTC) | no | no |
  | never | none | no | no |
  | archived on the Tuesday | Tuesday 12:00 | once | no |
  | **Reviewed** | | **3** | **2** |

  "Total Choices" is 7 in both weeks (the archived one is in neither) beside those 3 and 2. A
  second learner shows the larger figure: one choice, decided last week and reviewed this
  Tuesday, reads Total Choices 0 and Reviewed 1 this week, and Total Choices 1 and Reviewed 0
  last week. The page, the report and the download agree on each of four learner-and-period
  pairs. A learner with no review reads "Reviewed 0".
- **The cached context.** The rich build's choice rows carry each node whole, so the log rides
  along unread by any context reader. The statement is not changed here. Measured on a
  container graph, a learner with eight pending choices, fifteen builds a state: no review,
  35 and 48 ms (the median of each of two passes); one choice at both caps with ASCII notes (a stored
  property of 105,200 bytes), 41 ms; one at both caps with four-byte notes (1,205,200 bytes:
  the mapper's JSON is ASCII, so a four-byte character takes twelve), 40 ms; all eight with
  ASCII notes (841,600 bytes), 44 ms; all eight with four-byte notes (9,641,600 bytes), 58 ms.
  The hundredth review added at the door took 127 ms and 69 ms on the two full logs, and the
  page of the full four-byte log is 451,195 bytes. The live graph is a network away, where the
  bytes cost more than they do here; that was not measured.
- **The three live users** (read-only, the guard installed first, no service composed, each
  user's own node; read on `86bdfa38e` at 20:34 UTC and on the branch at 21:27 UTC, 0
  statements refused on each). No node of any label holds a `reviews` property. User 0 owns
  eight choices, users 1 and 2 none. For December in each user's zone, on both trees: Total
  Choices 0 and Decided 0 for all three. On the branch a "Reviewed" tile reading 0 and a
  "Reviewed Count" line reading 0 appear, and nothing else a live user sees moves.
- **Tests.** `tests/unit/services/activity/test_choice_review_log.py` (105: the limits, the
  request, the update request, the plan and its cap, the event, the log line, storage and the
  two censuses, the section, the file rule and the dry-run validator), eleven cases in
  `tests/unit/services/test_analytics_in_the_period.py` (the rule on its seeds, the report and
  the page), `tests/integration/routes/test_choice_review_log.py` (51: the door, its refusals,
  the concurrent pairs and the control, the other writers, the spawn, the text, the event, the
  page), 21 cases in `tests/integration/test_personal_vault_doors.py` and eight in
  `tests/integration/test_analytics_in_the_period.py`. On `86bdfa38e` (a detached worktree,
  the files copied in): the two new files do not import; with the review model alone copied
  in, 12 of the analytics unit file's 92 fail; 21 of the vault file's 74 fail (19 on the rule;
  the two file-deleted cases only by the graph census, which names the seeded key as no field
  there: the deletion they hold is not new); all 30 of the analytics integration file error at
  its fixture, whose seed adds reviews at a door that tree does not have.
  82 one-line mutations of the request, the limits, the plan, the door, the file rule, the
  count, the tile and the section, the file restored after each, also on SIGTERM and SIGINT:
  the 73 the unit files can see are each failed by one, at the first run. The 28 that change
  what a door answers were then run against the graph files alone: 27 are failed by them. The
  28th, the cap's refusal carrying the note as its `value`, is not: the door sends and logs no
  `value`, and the unit file fails it. The controls, each an instrument shown able to fail: the old-way
  pair above, in the tree as a test; the door itself written the old way, which the concurrent
  test fails; the count read before the lock, which the last-place test fails; the note
  written into the event, the log line, the cap's refusal and the NUL refusal, and the
  request's input shown in its refusal, each of which the text test fails; the count taken on
  the UTC day, and over the choices in the period alone, each of which the tile's seeds fail.
- **Found and not fixed.**
  1. *Remove a review*, named by its stored instant, is the first follow-up: a learner who
     mistypes has no way to take the note back. No edit and no backdating are built either.
  2. *A file's `options:` replaces options added in the app* (measured above), and a choice
     born of a file holds no `status`, `options` or `reviews` key until an app door writes
     one. Older than this change.
  3. *The option writers put an option's title in `ChoiceUpdated.updated_fields`*
     (`"Added option: {title}"`). The title is gone from their log line since this change;
     the event's text is left.
  4. *The rich context carries each choice's log* (above): at both caps with four-byte notes
     that is 1.2 MB a choice on every rich build and every whole-set read of the learner's
     choices.
  5. *A four-byte character is stored as twelve bytes*, in every JSON-stored field, because the
     mapper's JSON is ASCII.
  6. *An unreadable stored value is quoted in its refusal*: `UnreadableStoredValueError`'s
     message carries the value's first 80 characters, which for a corrupted log would be the
     start of a note. No door writes such a value.
  7. *Below the app's pin the Neo4j driver logs every statement's parameters*, a note
     included. `setup_logging` holds the `neo4j` logger at WARNING; the text test holds it
     there too.
  8. *A refused body reaches the learner as Pydantic's own text*: a note of spaces alone shows
     the toast "1 validation error for ChoiceReviewRequest note Input should be a valid
     string…" with a link to Pydantic's documentation. It is `parse_body`'s refusal, as the
     page's option and outcome forms answer it; theirs also carry the refused input back.
  9. *The page's two fold summaries are 20 pixels high at 375* ("Show N earlier reviews" and
     the fold beside the options), under the 44 the buttons hold.
  10. *After a revert, the UTC instants migration would stop on `Choice.reviews`*: its census
      stops on a JSON property holding stamps that no rule classifies. It refuses to census
      while its record is applied, as it is.
  11. *A form body sent as raw bytes that are not percent-encoded is read as Latin-1* by the
      form reader, so a hand-made client can store mojibake; a browser percent-encodes.
  12. `MODEL_ARCHITECTURE.md` carries two "updated" dates, its frontmatter's and one in its
      body.
  13. *The box's `maxlength` is the browser's count* (above): a note of characters outside the
      Basic Multilingual Plane is cut at 500 on the page where the door takes 1,000, and text
      pasted past the cap is cut without a word, as on every capped field of the app. The page
      admits nothing the door refuses for its length. A count under the box, or no `maxlength`
      and the door's refusal, is a choice for the forms together.
  14. *The page's other forms lose what is typed into them* when another control swaps the
      whole view (the add-option title, the decision's rationale, the outcome's text). The
      review box alone is kept.
  15. *A review added in another tab changes the review box's id* (measured in #1921's review,
      on its final head). The box's id carries the number of reviews the choice holds
      (`review_note_id`), so a review added in another tab between the typing and another
      control's swap of the view gives the answer a different box, and the note being typed is
      lost. A stable id needs the box cleared on the form's own success, and an `hx-on` handler
      on the form does not run for that: htmx removes a swapped-out element's handlers before
      it raises the after-request event.
  16. *A review and another control of the page sent inside one round trip* (measured in
      #1921's review, on its final head). With the review door's answer held 400 ms and the
      add-option door answering first with the view as it was before the append, the option's
      view is on the page, the review's answer lands on the section that was replaced and
      shows nowhere, the review is stored, and the note is still in the box: a second press
      stores it twice, and a review cannot be removed (1). The same class as row 6b's item 11.
      Queueing the page's requests (`hx-sync` on the view) would change every control of the
      page.
- **Found in review** (#1921, the first round, three findings). The box's `maxlength` against
  the door's count: true, measured, not changed, filed (13); the one definition is read by the
  request, the service and the box by the arc's answer of 2026-12-24. A note being typed lost
  to another control's swap: true, fixed (the page, above). A page test that took the review's
  day from the UTC clock where the page takes it from the reader's zone: true (red with the
  app's zone set to `Asia/Bangkok` at 22:11 UTC), fixed: the test reads each stored instant's
  day in the configured zone.

**Lesson:** a list kept on a node is safe at the door that appends to it and exposed at every
writer that merges keys it is handed. The append was the smaller half: the file rule came from
measuring what a sync does to the list an app door already wrote, before the new one existed.

## Row 8, measured (2026-12-25, #1922)

`main` was at `dd674a388`. No field is added or re-typed: the class holds 148 fields and the
same 47 staged marks, and `current_task_focus` and `primary_goal_focus` have their writer.
`current_principle_focus` stays staged (the first of the three readings above).

- **The census.** Nothing wrote either field, in the populator, the builder or a statement: both
  were `None` for every user at both depths, and neither carried a staged mark. The readers are
  the four and the nine the field table counts, and none of their branches had run with a value
  outside a test fake (one fake sets both by hand, to uids in its own active lists; no test
  asserted any reader's text). No relationship type for focus existed: `PURSUING_GOAL` is in the
  enum with no writer and no reader. The life path's `ULTIMATE_PATH` edge is the precedent the
  ruling names.
- **The edge.** One type, `FOCUSES_ON`, from the user to a task and from the user to a goal, at
  most one to each kind of far end. One type, because the first of the three readings takes
  focus as one idea across task, goal and principle, and a user's own edges already take their
  kind from the far end (`MASTERED` to a Ku or a PathStep). The kind is matched by label inside
  every statement that writes the edge or reads it for a page, and the context tells the two
  apart by which of its own lists holds the uid; a learner seeded with both has each reader
  return only its own. One property, `set_at`, an aware UTC instant stamped when the edge is
  created and kept when the same thing is pressed again. Nothing reads it yet. The type is in no
  registry config, as `ULTIMATE_PATH`, `PINNED` and `BOOKMARKED` are in none: the enum member
  and `contract: null` in the generated contract. A config entry is what lets a generic writer
  be handed a type, so its absence is part of the rule (below).
- **What the life path's edge taught.** Copied: one statement that deletes the older edge and
  merges the new, the stamp on create, the far end's kind matched inside the statement, the read
  as a pattern off the user's row. Not copied: it takes no lock before it reads the older edge
  (found and not fixed, 1), it decides the target by a read before the write, and it stamps a
  naive local time.
- **The move.** `UserBackend.move_focus`, one auto-commit statement. It matches the user and
  takes the user node's write lock first (the learner-state writes' idiom and order: the user,
  then the entity), matches the thing through the user's own `OWNS` edge under the kind's label
  and takes its lock too, reads whether its status is one a focus may hold, deletes the user's
  edges of the type to every other node of that label, and merges the edge to this one. The
  thing's lock is what makes the status it reads the status it writes by: without it a
  completion landing between the read and the merge left the older focus removed and the
  answer "refused" (the review's third round; seeded with a completion held open in a
  transaction while the move arrives: the move waits, reads the finished status, writes
  nothing and names the focus that stands). Its last clauses read the
  state it leaves, still under the lock, and that is its answer: this thing is the focus; or
  owned but not in such a status, nothing written, with the focus that stands; or nothing of
  that kind owned under the uid. No read follows the write. (The first build read the state in
  a second statement; the review found that a task deleted between the two was answered as not
  found after the older focus was already gone.)
  - *A pair.* Two tasks set as the focus at once through the door: every round of 12 ends with
    one edge and the drivers sent nothing again; the same at 60 rounds, twice. The probe
    of the statement alone, run before the build: 160 of 160 rounds with one edge over two starts and two users, no
    deadlock.
  - *The control.* The same statement without the lock, run as the test's control: it stops at
    the first round that ends with two edges and fails if none of 60 does. The probe of that shape, which is the
    life path's: from no focus, 39 of 40 rounds on a user with three edges and 40 of 40 on a
    user with 123 end with two.
  - *A mix, through the real doors.* The move beside the task's completion, its deletion, the
    creation of another task, a pin of it, and a vault sync's upsert of its node (an explicit
    transaction, the vault's kind, which no driver sends again): 12 rounds each in the test, and
    60 rounds each, twice, as a probe, on each of the three builds of the statement. No request
    ended in an error on any. On the final statement the driver sent a statement again 3 and 1
    times beside the pin and never beside the others, and the upsert was never the one ended
    (on the first build's: 3 and 3 beside the creation, 2 and 0 beside the pin). Beside the
    completion the move was refused (422) in 58 and 56 rounds of 60, the older focus standing:
    the move waits for the task and reads it finished. The class is on `main` for every write
    that takes the user's lock first (a learner-state write beside a pin deadlocked 5 and 2
    times in 40 rounds before the build, beside a task's creation 0 and 1): the move joins it
    and adds none.
  - *A task deleted while the move waits.* The door asks the domain for the owner first, so
    through the doors the delete did not land under the move in any local run. In CI it did,
    at the first round, on the first two heads: see the lesson. At the statements (the move
    beside the backend's delete, 36 rounds in the test and 180, twice, as a probe) two server
    answers were allowed for: the move ended with `EntityNotFound`, or the deleted node read as
    one with no properties; neither is a deadlock and neither is sent again, and the backend
    answers both as nothing owned, which the door answers as not found. Of the two, one was
    seen on the final statement (measured in #1922's review, on its final head): in 360 probe
    rounds `EntityNotFound` was raised 0 times; the deleted task was read as a node with no uid
    135 and 110 times of 180, as no row 2 and 2, and as a row 43 and 68. On the final statement
    the move answered moved in 18 rounds and nothing owned in 18 in the test's run, and in the probe's
    moved in 102 and 87 and nothing owned in 78 and 93; never an error, and no edge left
    behind. A statement was ended for a deadlock and sent again 5, 46 and 35 times (13 and 5
    before the thing's lock was taken early: the lock is held longer, against the delete's
    own). Any other client error stays an error (seeded: a `set_at` no edge property takes).
  - *The user's lock first, then the thing's.* Two other orders were measured before the
    build and not taken: the task's lock first deadlocks the task's delete (15 and 5 rounds of
    40) and the vault's upsert of it (4 and 0), and merging before locking deadlocks the delete
    of the older focus (17 and 8) and a learner-state write (1 and 3). The thing's lock after
    the user's is the order the merge itself takes; the statement takes it a few clauses
    earlier. The uid-ordered lock of #1920
    orders entity nodes; a user is not one, and the cycle measured is between two kinds of lock
    on the one user node, which uid order does not touch.
  - *No other writer can be handed the type.* The eleven statements that merge a type they are
    handed (the census `VARIABLE_TYPED_MERGES` holds them) and the one batch writer outside
    them: the universal backend's single and batch writers refuse a type no registry config of
    the source's label names; its properties writer and the batch builder (so the executor's
    unvalidated batch too) refuse it by `RelationshipName.is_one_per_user_and_kind`; the vault's
    Edge writer, the statement behind every link door and the statement a file's link fields
    are written by bind entities at both ends, so a user matches nothing; the hierarchy,
    lateral and semantic writers take closed sets the type is not in; the user backend's own
    shared edge writer has two callers, each naming a literal type. Each is handed the type in
    a test: on a real graph, in both directions between a user and that user's task, for the
    first seven (`tests/integration/test_focus_edge_has_one_writer.py`, 11), by the enum and
    the source for the rest.
- **The clear.** `UserBackend.clear_focus`: under the same lock, match the thing through the
  user's `OWNS` edge under the kind's label, delete the user's edge of the type to it and
  nothing else, and answer the state that leaves, read in the same statement. A page left open
  while the focus moved elsewhere clears nothing with its button, and the answer names the
  focus that stands. Pressed twice it answers the same.
- **Cleared when the task is completed or cancelled: the read decides.** No statement that
  finishes a task removes the edge. The focus is the edge's task while the context lists it
  among the open tasks, so a completed or cancelled task reads as no focus whichever write
  finished it, and no finishing statement is changed: the status primitive behind the page's
  control, the completion door, the bulk completion, the dependent scheduler, a vault line
  through `update_task`, the end-of-sync sweep's cancel, a vault file's upsert, a goal's two
  recomputes and `update_goal`; a delete removes the edge with the node. The other way, the
  finishing write removing the edge, was measured before the build and not taken: it puts the user's
  lock inside the status primitive, which then deadlocked the move in 12 and 2 rounds of 40,
  the task's delete in 17 and 1, and the vault's upsert of that task in 3 and 1 (the upsert the
  one ended, in a sync, which nothing sends again). A reopened task is the focus again, unless
  the focus has moved in between: the move deleted the older edge. A stale edge is at most one
  per kind and user, read by nothing, and removed by the next move, a clear or the thing's
  deletion.
- **A decision of this row: which statuses a focus may hold.** The ruling says completed or
  cancelled. This row reads the focus among the context's own lists, `active_task_uids` (draft,
  scheduled, active, blocked) and `active_goal_uids` (active), which goes one step past it: a
  paused or postponed task, and a failed one, reads as no focus, comes back when it is resumed
  unless the focus has moved, and cannot be made the focus (the door answers 422 and writes
  nothing). It was decided on Mike's behalf by the arc and is his to reverse. The reason: every
  reader looks the uid up in those lists, so a focus outside them showed the header the words
  "Current Task" for a paused task and told the schedule card to advance a goal that is not
  being pursued. One definition holds it: `FOCUS_KINDS` takes each kind's statuses from the
  parameters the context's statements list open tasks and active goals by, the door's statement
  and the page's read take theirs from it, and the populator reads the focus only among the two
  lists. Reversing it for one status is that one status list and the populator's membership
  test (the key would have to carry the status with the uid). The test seeds a task and a goal
  in every status their types allow and asserts that the door admits exactly the statuses whose
  things the context lists, and that the page's read and both depths show exactly those.
- **The goal: the same rule.** The ruling names no clearing rule for the goal; this row takes
  the task's. An achieved, archived, cancelled, failed, paused or draft goal reads as no primary
  goal and cannot be made one; active again, it is the primary goal again unless another took
  its place. Also the arc's decision, and his to reverse, by the same definition.
- **The read.** One key, `focus_uids`, the uids the user's edges of the type reach, on the
  user's row of a statement each build already runs: `CONSOLIDATED_QUERY` (standard) and the
  learner-state statement (rich), beside the life path's designation and not in the largest
  statement. `UserContextPopulator.populate_focus` writes both fields from it at both depths.
  The plan-cache guard passes over the edited statements (15) and so does the
  statement-equivalence test (11, its list of the merged map's keys taking the new one). On a
  seeded learner (150 tasks, 60 open; 30 goals, 10 active; a focus of each kind) the third-run
  `result_available_after` is 5 ms for `CONSOLIDATED_QUERY` as built and 4 ms with the key
  reading nothing, 1 ms and 1 ms for the learner-state statement; the largest registry
  statement is unchanged at 13,413 characters. The build's wall time, the median of 40 with the
  two variants interleaved: standard 17.13 ms as built and 17.09 ms with the key reading
  nothing; rich 60.86 ms and 62.65 ms. No difference outside the run's noise. A statement of
  its own was measured before the build and not taken (one more round-trip at the standard depth:
  16.03 ms against 15.36 ms in that run).
- **The readers, with a real value.** Under the rule the value is always in the list its reader
  searches.
  - The header's focus line (`GET /api/personal-header`, a rich build, on Insights and the six
    activity list pages): "Focus: " and the task's title. The header names the task only; the
    primary goal is in no line of it (left as it is). The label and the title ran together on
    the page ("Focus:Draft the report"), in a line no user had seen with a value: the label
    takes a gap.
  - `/api/context/dashboard` (`tasks.current_focus`, `goals.primary_focus`) and
    `/api/context/analysis` (`top_priorities.task_focus`, `goal_focus`) carry the two uids. No
    page, prompt or Askesis reader takes them.
  - The schedule-aware recommendations (the Insights card "What should I do right now?") name
    the primary goal by its title with its progress, and stop naming it when it is achieved.
  - The relevance of a contextual task or habit: +0.2 when it serves the primary goal.
  - The stats aggregator's recommendation when a primary goal is set among more than five.
  - `GoalsSchedulingService.get_schedule_aware_next_goal` adds 0.15 for the primary goal, and
    no door reaches it (found and not fixed, 5).
  - **The daily plan's rationale was wrong with a real value and is fixed.** It said "Tasks
    aligned with primary goal" whenever a primary goal was set, whatever the plan held. It says
    so when a planned task contributes to that goal, and "General task completion focus"
    otherwise; tested each way on one seed through the plan itself. The ranking is untouched.
- **More open tasks than one page.** A learner with 120 open tasks whose focus is the first
  created, the last, and one in the middle: the header shows that task's title each time, and
  the words "Current Task" never. The header looks the title up in the rich build's task rows,
  which are the whole set the open list is taken from, so the fallback is not reachable under
  the rule.
- **The doors.** `POST /api/tasks/{uid}/focus` and `/focus/clear`, and the same two under
  `/api/goals`; no body beyond the CSRF token. Each asks the domain whether the thing is the
  caller's (404, identical for another user's, a template, a uid of the other kind and a uid
  naming nothing), then `UserService.set_focus` or `clear_focus`, whose statement matches the
  owner again under the lock. Not open or not active: 422, nothing written. Without the token:
  403. A GET: 405. An HTMX caller is answered with the section, any other with the state. The
  owner of the write is `UserService`: the edge is the user's, and the service drops the cached
  context itself and at once (no event), so the header shows the new focus on its next load,
  with no restart; tested at the route, the header read before and after a press, a move and a
  clear. Two learners, each with a task focus and a goal focus: neither's move, clear or read
  touches the other's, and one's page section for the other's task is not found.
- **The pages.** A focus section under the badges of the task's page and the goal's, in a
  region the page renders and loads (`GET /tasks/{uid}/focus`, `GET /goals/{uid}/focus`:
  owner-verified, writing nothing), read by one statement and no context build. No focus: a
  button, "Make this my focus" ("Make this my primary goal"). This is the focus: "This is your
  focus" with "Clear focus". Another is: the button, and under it a muted line, "Your focus
  now:" with a link to that task. A paused or postponed task (a draft or paused goal): one
  muted line saying only an open task (an active goal) can be the focus, and no button. A
  finished thing: no region. A press swaps the inside of the region alone, so nothing typed
  elsewhere on the page is lost, and the answer is what the graph holds: a stale tab's button,
  pressed after the focus was set in another tab, shows this task as the focus, and the other
  tab's section names it on its next load. A node that holds no status (a vault file whose
  `status:` line was emptied) is not open: its section says so, where the first build answered
  500 (the review's find). The section parses no stored status at all: the statement's verdict
  decides what it shows (the review's second find: a stored word the section could not read).
  A read that fails answers its own status (503 for the graph), never "not found" (the
  review's find). Measured in a
  headless browser at 375px and 1440px over the pages a throwaway test-container session
  served, light, and dark at 375px for four states (32 shots, handed to Mike with the pull
  request): no page overflows sideways; each button is 44px high at 375px and 40px at 1440px;
  a long title in the muted line wraps onto a second line; Tab reaches the button, then the
  link. The region is `aria-live="polite"`, so a press is announced; no neighbouring section of
  these pages has a live region, and their controls change the page unannounced.
- **The vault.** A focus task behind a `🆔` line: ticking the line completes it on the note's
  sync and the read shows no focus at both depths and on the page, the edge untouched;
  un-ticking reopens it and it is the focus again; cancelled and reopened in SKUEL the same
  (`tests/integration/test_focus_follows_a_vault_line.py`, on the vault round-trip rig). Focus
  has no vault key and no line token.
- **The three live users** (read-only, the guard installed first, no service composed, each
  user's real User node, read 2026-12-25T01:06Z, no statement refused): no edge of the type exists (the server reports the type
  unknown). User 0 holds 1 open task and 2 active goals; users 1 and 2 hold none. Both fields
  are `None` for all three at both depths, on `main` and on the branch: nothing a live user
  sees moves until a button is pressed.
- **Tests.** `tests/integration/routes/test_task_and_goal_focus_doors.py` (34),
  `tests/integration/test_focus_edge_has_one_writer.py` (11),
  `tests/integration/test_focus_follows_a_vault_line.py` (1) and
  `tests/unit/test_task_and_goal_focus.py` (51). On old source every one of the four files
  fails at import (no `FOCUSES_ON`, no `FOCUS_KINDS`). Mutations, one for each line of the
  rule (the lock, the delete of the older edge, each label match, the owner match, the status
  lists, the read's key at each depth, the populator's two membership tests, the clear's uid
  and label match, the answer read after the write, the cache drop, each door's method and
  token, the two refusals, the rationale, the section's states, the review's fixes): 62 on
  the first build, of which 56 failed a test at once. Three survived for a seed the tests
  lacked, were given it, and fail one now: any client error answered as nothing owned (the
  seed above), the clear matching no label (a goal's clear handed the focus task's uid), and
  the page's read naming a focus of the other kind (a goal focus alone, read from a task's
  page). Three survived as equivalent, each route without its own owner check, because the
  statement matches the owner itself. On the final build there are 68 (the clear's and the
  service's rewritten for the statements that answer their own state, and the thing's lock),
  and 65 fail a test (measured in #1922's review, on its final head; this sentence first said
  66): the fragment without its owner check is one of them now, since a failed owner read must
  answer its own status. Three survive. Two are equivalent, the two doors without the route's
  check: the statement-level test holds the owner match, and the route's check keeps the
  doors on the one ownership path every other door takes. The third is the catch of
  `EntityNotFound` in `UserBackend._focus_state`, which the move no longer meets since it
  takes the thing's lock; the catch stays (the clear and the page read share the function and
  were not probed under a delete). A stale assertion made one run of
  the mutations lie: a door test left failing by the last fix "killed" every mutation the
  unit file did not, and five verdicts were re-run after it was corrected (two of them the
  survivors above).

- **Found and not fixed.** First, measured in #1922's review, on its final head, and
  fixed in #1923 ([§ The offline cache follows the account, measured](#the-offline-cache-follows-the-account-measured-2026-12-25-1923)):
  *the offline cache keeps an account's pages for whoever comes next.* In
  `static/service-worker.js` every GET outside `/static/` goes through `networkFirst`, which
  keeps each ok response whose `Cache-Control` does not say `no-store` in the runtime cache
  and, when the network fails, answers from `caches.match(request)`. Nothing clears the runtime
  cache at sign-out, and the cache key is the URL: no account is part of it. So on one
  browser, offline, whoever comes next can be shown what the earlier account opened: its
  lists, every detail page, every HTMX fragment, and the answers at URLs every account shares
  (`/api/personal-header`, which since this row carries the focus task's title). `/logout`
  ends the session in the graph and clears the cookie; it says nothing to the worker.
  1. *The life path's designation can leave two `ULTIMATE_PATH` edges*
     (`LifePathBackend`, the statement that merges the edge): it reads the older edge with no
     lock held, so two designations at once each see none. Measured on its exact shape, 40
     rounds a pairing on a user with three edges and on one with 123: from no designation 39
     and 40 rounds end with two edges; from an existing one, 18 and 33 rounds with two edges and
     22 and 7 deadlocks. The designation is one the learner sees. No test of it runs a pair.
     Read and not measured: nothing drops the cached context after a designation, so the next
     reader may see the older one until the cache ages. Both fixed in #1931
     ([§ measured](#one-life-path-under-designations-at-once-measured-2026-12-28-1931)).
  2. *`PURSUING_GOAL` is in the relationship enum with no writer and no reader*; three comments
     name it as an example (`core/models/user/user.py`, the batch builder, the executor).
  3. *`Neo4jQueryExecutor.create_relationships_batch` validates no type and binds any label*;
     its one caller is a test. It is now refused the focus type by the builder; any other
     user-edge type it is handed, it writes. The builder writes the type into the statement as
     it is handed, so its refusal holds for the member's own spelling and not for a string that
     only the server reads as the same type (the review's find); no caller hands it one.
  4. *Two meanings of `task_focus`*: `/api/context/analysis` answers the task the learner
     marked, `/api/context/next-action` the first task of the plan, under the one key.
  5. *`get_schedule_aware_next_goal` has no door*: the facade delegates to it and nothing calls
     the facade's method.
  6. *The section is taller in one state than the region reserves.* The region reserves one
     button's height (44px), which a state of one row fills, so nothing below moves when it
     loads: no focus, not open, and this-is-the-focus on a task (on a goal too at 1440px). Two
     states are taller and move the page below them once, as the section loads: the line that
     names another focus (24px at 1440px; 48px at 375px with a title of two lines), and at
     375px "This is your primary goal" with its button, which wrap onto two rows (36px).
     Reserving the taller height leaves a gap under the button in the common state; rendering
     the state with the page takes a focus read into the detail route the six activity types
     share. Where the control sits is Mike's to move, and either goes with that.
  7. *A focus press beside another control that swaps the whole view* (read, not run in a
     browser): the region's id is stable, so the press's answer lands in the re-rendered region;
     that region's own load, sent after the swap, can read just before the press's write and
     land after its answer, showing the older state until the page is loaded again. The button
     holds nothing typed.
  8. *`RELATIONSHIPS_ARCHITECTURE.md` counted the enum's members by hand* (59 of 166 with a
     trait, 107 without, where `main` held 60 and 106); corrected here to the generated
     contract's figures, and still a hand count.
  9. *A build already running when a write drops the cache is cached after it* (the review's
     find; read, not run). Readers that miss together share one rich build; a drop removes the
     cached context and not the build in flight, so a build that read the graph before the
     write is cached when it settles and served for up to five minutes. It is every write's,
     not the focus's: the header "shows the new focus on its next load" outside that window.
  10. *Deleting a goal drops no cached context* (the review's find; read, not run): the goal's
     delete door reaches the shared `delete_for_user`, which publishes nothing, where a task's
     publishes `TaskDeleted`. A cached context lists the deleted goal among the active goals,
     and so as the primary goal if it was one, for up to five minutes.
  11. *The header is loaded once a page* (the review's find; read, not run in a browser):
     completing the focus task from its card on a list page replaces the card and not the
     header, which names the task as the focus until the page is loaded again; reopening it
     the other way round.
  12. *The state read's filter on the user's focus is held by no test* (measured in #1922's
     review, on its final head): with the line removed (`_focus_state_read`,
     `WHERE f.status IN $statuses`) the doors file's 34 tests pass. What it would break is
     another task's page naming a finished focus under "Your focus now:".

**Lesson:** a check before the write moves a race out of a test's reach, not out of the code.
Through the doors the task's delete never landed under a waiting move in 60 local rounds,
twice, because each door asks for the owner first and the window left is one statement wide; at
the statements it landed in two rounds of three, and the server's answer there
(`EntityNotFound`) is neither a deadlock nor a refusal the door had a word for. CI's runner
then found, at its first round, the interleaving the laptop never showed: the write, the
delete, and a second statement that read the answer. A concurrency test names the layer it
runs at, the statement is run bare at least once, and a door's answer comes from its write.

## The offline cache follows the account, measured (2026-12-25, #1923)

`main` was at `806bded07`. A security fix built after row 8, on the ruling of 2026-12-25 ("RE
the security find on main: let's go with your recommendation"): the worker's runtime cache is
cleared at sign-out and when a different account signs in, and the signed-in account keeps
offline reading of its own pages. No context field, no statement, no server code and no model
changes; `static/service-worker.js` is the one source file edited.

- **The defect, as measured.** The composed app from `main` on `http://localhost`, over a
  throwaway test-container graph with two seeded accounts, in headless Chrome 159 and headless
  Firefox 162, the worker registered and controlling; "offline" is the app's listener taken
  down. Account A signs in and opens `/tasks`, its task's page, `/insights` and the header
  fragment: the runtime cache holds 22 answers (21 in Firefox). A signs out: the cache holds
  the same 22 (21). Offline, the three pages and the fragment (a 200) each show A's content.
  Then A's session is ended without a sign-out (its graph session revoked, its cookie dropped)
  and B signs in: offline, B asking A's task page, `/tasks`, `/insights` and the header
  fragment is shown A's content each time. B's own pages answer offline with B's content. The
  same in both engines.
- **Where the orchestrator's brief was wrong.** A task's page is `/tasks/detail?uid=…` with fragments such as
  `/tasks/detail/content?uid=…`, each a query-string URL kept under its own key, not a path
  uid. `/logout` answers `GET`, `HEAD` and `POST`, each a 303, not `GET` alone. The app sends
  `Vary: Cookie` on these answers and it separates nothing in the Cache API: the `Request` a
  worker holds exposes no `Cookie` header, so one account's entry matches another's request.
  `PWA_ARCHITECTURE.md` listed 6 of the 10 precached files and named `bootstrap.py` as the
  home of the PWA routes; both are corrected. The three `no-store` answers are as it
  says.
- **The census.** A session begins at two doors, the only callers of `set_current_user`:
  `POST /login/submit` and `POST /register/submit`, both sent by a native form (a navigation).
  It ends in a browser at `/logout` (three links: two in the navbar, one in `auth_api.py`), at
  `AuthContextMiddleware` clearing a cookie whose graph session is missing, revoked, expired
  or another user's (on whatever request comes next), and at the cookie's 30-day age or a
  development restart with a new key. It is ended from elsewhere by a password reset, a role
  change, a deactivation and a hard delete; none of those tells the browser anything until its
  next request. `/login` redirects a reader who is signed in, so the form is only shown to a
  browser with no session; a sign-in page left open can still post over a live session. The
  worker keeps every ok answer that does not say `no-store`: pages, HTMX fragments,
  query-string URLs, `/manifest.json`, public pages. It keeps no redirect (a navigation's is
  opaque and not ok) and no 401.
- **The mechanism.** The worker watches the session doors and empties its own runtime cache:
  at a `GET` to `/logout` on its own origin (when seen, and again when answered; it answers
  the `GET` as before), at any other method to that path and at a `POST` to either sign-in
  path (when seen, without answering it, and again at the next navigation, the redirect such
  a request is answered with), and when `/login` is answered ok and not redirected. It
  compares the request's origin with `self.location.origin`, then the path. A count is raised
  at each emptying; `networkFirst` reads it before the fetch and keeps the answer only if it
  has not moved. A door left to the browser is counted until a navigation follows it, and
  while one is counted no answer is kept. A refused sign-in is answered with the form again
  at the sign-in's own path, with no navigation after it; a sign-in sent from that page (its
  `referrer` is a sign-in path on this origin) takes the refused one's place in the count. Nothing is read from the cache before the latest
  emptying has ended, nor after one that failed until one succeeds (tried at each
  navigation); a failed emptying leaves the server's answer as it was. `CACHE_VERSION` is
  `skuel-v47`. The worker sees a sign-in `POST` sent
  from a page it does not control, a hard-reloaded one included (both engines): MDN's page on
  the fetch event says it fires for "implicit network requests to load pages", and "if
  `respondWith()` is not called in the handler, then the user agent automatically makes the
  original network request".
- **Why not `Clear-Site-Data`.** On a 303 over `http://localhost`, both engines: `"cache"`
  leaves both caches, `localStorage` and the registration as they were; `"storage"` deletes
  both caches, clears `localStorage` and unregisters the worker, and in Chrome the navigation
  did not finish in 20 seconds when the answer passed through the worker (in Firefox it did);
  `"cookies"` touches none of them. MDN: `"cache"` is "locally cached data (the browser cache,
  see HTTP caching)", `"storage"` is "all DOM storage", service worker registrations included.
  The W3C draft: the header is "only respected on responses fetched over network, and not
  those served by a service worker". A page message was not built: the sign-in pages do not
  register the worker. An account marker on every answer was not built: more code on both
  sides, and it still needs the sign-out watch and the count.
- **The sign-in page, the third door.** Asked for by the orchestrator as one measurement and
  included because all four of its conditions held: it is one constant, a five-line function
  and one line in `networkFirst`; the worker tells the page shown from a signed-in reader sent
  on, in both engines (B signed in asks for `/login`, lands on `/today`, and keeps its
  answers; B's session revoked, one online visit lands on `/login?next=%2Ftasks`, and no kept
  answer holds B's content); rules 3, 4 and 5 hold with it in the walk; and it has its own
  stand-in cases (four) and mutations (seven in the worker, one in the pin). Not widened to
  any other signed-out page.
- **Rule 5, the race.** Today's worker opens the cache after the answer arrives, so a late
  answer makes a deleted cache anew (a put through a handle taken before the delete lands in
  a cache no name reaches; one opened after it makes the cache again: both engines). On a
  stand-alone site, 10 rounds a cell, the same in both engines:

  | The worker | An answer in flight when the sign-out passes | An answer fetched after the sign-out is sent and before it is answered |
  |---|---|---|
  | empties once, no count | kept 10 of 10 | kept 10 of 10 |
  | and compares the count before it keeps | kept 0 of 10 | kept 10 of 10 |
  | and empties again when the sign-out is answered | kept 0 of 10 | kept 0 of 10 |

  The last row is what was built. On the real app the walk drives both once an engine, with
  the rig holding an answer for 1.5 seconds: kept on `main`, not kept on the branch. The
  sign-in's interleaving was driven on the stand-in only: an answer of the earlier session
  that lands after the `POST` is seen is not kept; one fetched after the `POST` and before the
  redirect is not kept; one asked for before the redirect and answered after it is not kept.
  One corner is not closed, and was driven: if a tab navigates under a live session between
  another tab's sign-in `POST` and its answer, that navigation is taken for the redirect, and
  what the tab fetches after it is kept (the page and the fragment were both answered offline
  afterwards). It needs a session live in the browser, a sign-in sent from another tab, and
  the first tab's navigation inside the sign-in's round trip. Two more of the kind were
  raised in the review and driven: two sign-ins unanswered and the first answered by a
  redirect to a page that redirects again (`next=/cal`), whose two navigations take both
  counts (the first account's page and fragment were answered offline after the second
  signed in); and a refused sign-in's form sent again while another tab's sign-in is
  unanswered, after a navigation has taken the refused one's count (the other account's
  fragment was answered offline). The worker counts navigations and cannot tell which
  sign-in one answers. `FetchEvent.resultingClientId` might; not measured.
- **The upgrade.** A browser holding the `skuel-v46` worker and A's answers (12 or 13 of them)
  makes one online navigation to the sign-in page, which does not register the worker: after
  it only `skuel-v47-static` exists, and A's pages asked for offline are the offline page
  (both engines, the new worker served in place of the old). web.dev lists "a navigation to an
  in-scope page" as an update trigger. A browser that never comes online again keeps the old
  worker and its cache.
- **Each rule and what holds it.** On the stand-in, `tests/js/service-worker-session-doors.test.js`
  (42 cases) and `tests/js/service-worker-no-store.test.js` (2), through a loader whose
  `caches` holds what is put, answers `match` and records each `delete` (which can be made to
  fail and can be held), and whose `fetch` can fail and can be held (`tests/js/helpers/load-service-worker.js`). In a real browser, the
  walk, one line a rule and engine.
  1. *After a sign-out nothing is answered from the cache*: ten cases (a navigation's
     sign-out, nothing read once it is sent, a `POST` and a `HEAD` to the path and what is
     fetched after each, a sign-out pressed with no network, and the two of rule 5); walked in both engines (three pages the offline page, the fragment a 503,
     no kept answer holding A's content).
  2. *After another account signs in, nothing of the earlier one*: a case for each sign-in
     path, one for an answer in flight, one for what is fetched before the redirect, one for
     the redirect, one for two sign-ins sent before either is answered, four for which
     sign-ins are counted (one sent from a sign-in's answer when none is counted, and three
     sent from elsewhere), and the sign-in page shown; walked in both engines with A's session revoked and its
     cookie dropped.
  3. *The signed-in account keeps offline reading*: the case that reads back with no door
     passed, the pages opened after a sign-in staying, a refused sign-in and its retry
     counted as one, nine requests that are not doors (a `POST` elsewhere, a `GET` to a sign-in path,
     paths that only begin like a door, and each door's path on another origin), and the
     three ways the sign-in page is asked for without being shown (a redirect, a followed
     redirect, no network); walked in both engines, and again after a wrong password
     followed by the right one.
  4. *The static cache is untouched*: two cases; walked (the 13 static files held before the
     first emptying, 14 in Firefox, all held after the fourth).
  5. *No answer fetched before an emptying is kept after it*: the cases above, and four for
     an emptying that fails or is slow (the sign-in page and the sign-out's answer are still
     delivered; nothing is read from a cache that could not be emptied, and reading returns
     once it has been; nothing is read while an emptying is under way); the two of the table
     walked.
  6. *Old caches go at activation*: one case, seeded with `skuel-v46` caches; walked (caches
     of an older name, made by hand before the worker is first registered, are gone once it is
     active).

  The pin, `tests/unit/adapters/test_service_worker_session_doors.py` (11): the routes that
  begin or end a session are derived from the handlers that call `set_current_user` or
  `clear_current_user` and compared with the worker's list; no other code sets the session's
  user or clears the session; the handler at the sign-in page's path redirects a signed-in
  reader.
- **Red on old source, mutations, controls.** On `main`'s worker 24 of the 42 cases fail, each
  for the kept answer it names, and 2 of the pin's 11; the other 18 and the two `no-store`
  cases are controls and pass. The walk on `main` (its first seven lines): rules 1, 2 and 5
  and the sign-in page FAIL in both engines, rules 3, 4 and 6 PASS. On the branch all eight
  lines PASS in both. 55 mutations, one at a time, and every one fails a test at once: 27 of
  a line of the rule, 21 that make a control fail on purpose (every one of the 44 stand-in
  cases failed under at least one), 7 of the pin (a door added on the server, a door dropped from the worker, a
  session begun or ended past the helpers, the sign-out moved, a sign-in that also answers a
  `GET`, the sign-in page shown to a signed-in reader). The walk's own race check lied once:
  it asked the cache for the held answer with a bare URL, which never matches an entry stored
  with `Vary: HX-Request`, so it read "not kept" on `main` too; it was found by running the
  walk on `main`, and corrected before either result here was taken.
- **Found by the review, and fixed in this change.** The first worker pushed (`5d00e0abb`)
  remembered a sign-in as one mark, cleared at the next navigation: two sign-ins sent before
  either was answered left the first account's answers for the second. A sign-out sent as a
  `POST` or a `HEAD` was emptied once, when seen, so an answer fetched before the server
  ended the session stayed. And a `caches.delete` that failed turned the server's answer to
  the sign-in page into the offline page, and the sign-out's into an error. Doors left to the
  browser are counted now and nothing is kept while one is; an emptying cannot fail the
  answer. 12 of the 44 cases fail on that first worker. The app itself sends a sign-out only
  as a `GET` navigation. The second worker pushed (`5d327e6c8`) counted every sign-in, and a
  wrong password is answered with the form, not a redirect, so its count was never taken
  down: after a wrong password and then the right one the page landed on was not kept, and
  the next navigation emptied the cache once more. Walked as the eighth line: FAIL on that
  worker in both engines (the page not kept, the fragment a 503 offline), PASS on the final
  one; 1 of the 44 cases fails on it. The fix was a regression of the one before it, found
  by the review and not by the walk, which had no wrong password in it. The third round's
  findings are items 5 and 7 of the list below: not fixed, for the reasons given there.
  The fourth round, on the final head (`bcd7612ac`), raised two costs to offline reading,
  neither a leak; both are accepted and are items 9 and 10 of the list below (measured in
  #1923's review, on its final head).
- **CI.** The `js` path filter did not name `static/service-worker.js`, so a change to the
  worker alone would have run none of its vitest cases; it is added.
- **Browsers.** Run: headless Chrome 159 and headless Firefox 162 on Linux, on
  `http://localhost`. Not run: Safari (WebKit) on any device, any mobile browser, an installed
  PWA window, and a device in airplane mode (the listener going down fails a fetch the same
  way; `navigator.onLine` stays true). For WebKit the Service Worker specification is what is
  known: a navigation's fetch event is dispatched by the registration whose scope holds the
  URL, whatever the method. The first person to use SKUEL on an iPhone should walk four
  steps, with two accounts, and again from the installed app:
  1. Sign in as the first account; open Tasks, one task's page and Insights.
  2. Sign out. Turn airplane mode on and ask for each of the three addresses again: each must
     show the "You're offline" page, none the first account's content.
  3. Turn airplane mode off and sign in as the second account. Turn it on and ask for the
     first account's task page, Tasks and Insights: the offline page each time.
  4. Turn it off; as the second account open Tasks and Insights. Turn it on and open them
     again: the second account's own content.
- **What it costs the signed-in account** (accepted): any sign-in attempt empties the cache, a
  wrong password included; a Sign out pressed with no network empties it though the server
  never ended the session; any request from this origin to `/logout` empties it.
- **Found and not fixed.**
  1. Fixed in #1924 ([§ Nothing of an account's pages is left in the browser after a sign-out, measured](#nothing-of-an-accounts-pages-is-left-in-the-browser-after-a-sign-out-measured-2026-12-25-1924)):
     *htmx's history cache keeps the earlier account's page* (`localStorage`, key
     `htmx-history-cache`). A changes a list filter on `/tasks` (the list answers with
     `HX-Push-Url`, and htmx stores a snapshot of the page before it pushes): the key holds
     40,284 characters with A's content, in both engines, after A signs out and after B signs
     in. Not driven: whether any ordinary navigation shows it to the next account (by
     reading, a snapshot is replaced when the next account leaves the same URL by a push, so
     reading it takes the browser's developer tools or a script on the origin). htmx's own
     documentation names the remedy: `hx-history="false"` "can be used to prevent sensitive
     data entering the localStorage cache", and `historyCacheSize` "can be set to `0`".
     Either changes what Back does inside a filtered list.
  2. Fixed in #1924 ([§ Nothing of an account's pages is left in the browser after a sign-out, measured](#nothing-of-an-accounts-pages-is-left-in-the-browser-after-a-sign-out-measured-2026-12-25-1924)):
     *Back after a sign-out restores the earlier account's page from memory.* A opens
     `/tasks`, signs out, Back is pressed: Chrome and Firefox each restore the page from the
     back/forward cache (`pageshow` with `persisted` true, a mark left in the page still
     there), online and offline. Chrome with that cache switched off: online, Back reaches
     the server and lands on the sign-in page; offline, on `main` it was A's page from the
     worker's cache (rule 1 makes that the offline page; not walked again with that cache
     off). The worker cannot reach
     the back/forward cache; `no-store` on signed-in pages or a reload on `pageshow` each
     can, and each is a decision.
  3. *The sign-out is a `GET`* (and answers `HEAD` and `POST`), so anything on this origin
     that requests `/logout` ends the session, and now empties the cache: the cookie is
     `SameSite=strict`, so a request from another site carries none. Read, not run: a lesson
     body is rendered through `markdown` with no sanitising, so an image in a content-vault
     file whose address is `/logout` would sign out each reader who opens it. Not every place
     user text is rendered was read. The worker's rule is on the path under any method, so it
     holds if the sign-out becomes a `POST`.
  4. *A session that ended without a sign-out, on a browser that stays offline*, keeps its
     cache readable until that browser next reaches the server (the sign-in page shown, or a
     sign-in sent, empties it). The ruled rule does not ask for more.
  5. *The two-tab corner* of rule 5 above, in its three driven forms. Each needs a second tab
     acting on the browser inside one sign-in's round trip. Closing it exactly needs the
     worker to tell which sign-in a navigation answers: by answering the `POST` itself
     (ruled out for this change) or by `FetchEvent.resultingClientId` (not measured in
     either engine, and unknown in WebKit).
  6. *The counts and the failed-emptying mark are in the worker's memory.* If a browser
     stopped the worker between a sign-in `POST` and its redirect, the second emptying would
     not happen (the first one has), and a cache that could not be emptied would be read
     again (raised in the review; a durable mark would be written to the storage that has
     just failed, and was not built); not measured, and a browser stops a worker only when it
     is idle. What makes `caches.delete` fail in a browser was not found in the
     specification or driven.
  7. *A door asked for under a percent-encoded spelling* (`/login/%73ubmit`) is not seen as
     one: the worker compares the URL's path as spelled and the server decodes it first.
     Raised in the review; read, not run. No page of the app sends one, and someone who
     types one has the browser in hand.
  8. *The fetch handler has two branches that do the same thing* (an HTML or HTMX request, and
     "everything else", both `networkFirst`); left as it is.
  9. *The sign-in form sent twice from one page (a double click) is counted twice* and
     followed by one redirect (measured in #1923's review, on its final head, on the
     stand-in): after the redirect the runtime cache held nothing of the landing page or its
     fragment; after the next navigation it held that page and its fragment, and the count
     was back at nought. No account is answered with another's content. The learner loses
     the landing page offline until it is next visited online. Accepted as a cost. Not
     driven: whether a double click reaches the worker as two POSTs in Chrome or Firefox.
  10. *A sign-in page asked for while signed out and answered after another tab has signed in
      empties the new account's cache* (measured in #1923's review, on its final head, on the
      stand-in): `/today` was kept before the old answer arrived and nothing after it. It
      empties more, never less. Accepted as a cost. A small fix is ready and was tried on a
      patched copy of the worker, not in the tree: `networkFirst` acts on the sign-in page
      only when no emptying has happened since its request began; with it `/today` stays, and
      a sign-in page shown with no emptying since still empties.

**Lesson:** run a new check on the old source before trusting its PASS. The walk's race check
passed on the fixed worker and would have passed on the broken one, because the question it
asked the cache could never be answered yes; only the run on `main`, where a FAIL was owed
for a different reason than the one printed, showed it.

## Nothing of an account's pages is left in the browser after a sign-out, measured (2026-12-25, #1924)

`main` was at `aa64b8d8f`. A security fix built after #1923, which measured these two leftovers
and did not close them. The ruling of 2026-12-25, taking the recommendation put to him:
nothing of an account's pages is left in the browser after a sign-out; htmx's history
snapshots are removed where a session ends or begins and Back inside a session stays as it
is; a page that Back restores from the back/forward cache is reloaded when the session it was
rendered for has ended. No context field, no statement, no server code and no model changes;
`static/js/skuel.js` is the one source file edited, and `CACHE_VERSION` is bumped because the
worker precaches it.

- **The leftovers, as measured.** The composed app from `main` on `http://localhost`, over a
  throwaway test-container graph with two seeded accounts, in headless Chrome 159 and headless
  Firefox 162; "offline" is the app's listener taken down. Back is a real history traversal
  (`history.back()` over the DevTools protocol, `WebDriver:Back` over Marionette), and "from
  the back/forward cache" is read from the page: its `pageshow` reported `persisted` true and
  the server was asked for no page. A signs in, opens `/tasks`, sets the Priority filter (the
  list answers with `HX-Push-Url`): `localStorage['htmx-history-cache']` holds one entry for
  `/tasks`, 42,392 characters with A's two tasks. A signs out, B signs in: the entry is still
  there. Three things then show A's pages, in both engines:
  1. *Back after a sign-out* restores A's filtered list from the back/forward cache, online
     and offline.
  2. *The snapshot is reachable.* With the back/forward cache switched off, B's third Back is
     a `popstate` that htmx answers from the key with no request: A's unfiltered task list on
     B's screen. With that cache on, B's second and third Back show A's pages from it.
  3. *Forward in a second tab* after the first tab's sign-out shows A's `/goals`; a sign-in
     page left open in one tab signs B in over A's live session and Back in A's tab shows A's
     pages; A's session revoked on the server, the next page landing on the sign-in page and
     B signing in there: Back shows A's pages; a tab A left open, used after B signed in,
     writes A's page into the key again and shows A's page shell around B's list; the sign-out
     followed with no network, then Back three times: A's pages.
- **Where the orchestrator's brief was wrong.** `Cache-Control: no-cache` is sent on `/static/`
  only, not on pages. Three forms post to a sign-in route (the sign-in page, the registration
  page and the landing), not one sign-in page. A snapshot is written by more than the Activity
  lists' filter: `HX-Push-Url` on the six lists, `HX-Replace-Url` on search and the teacher's
  forms list, `hx-push-url` on the detail navigation, and by htmx itself at the start of each
  history restore. No tracked text repeated the first; the second and third are stated in
  `AUTH_PATTERNS.md`, `PWA_ARCHITECTURE.md` and the `ui-browser` skill.
- **The census.** What this origin keeps in a browser: the session cookie (`HttpOnly`) and the
  CSRF cookie; the worker's two caches (#1923); and `localStorage`: htmx's snapshots, the
  theme, a collapsed sidebar per sidebar, the calendar's hidden types, the Askesis mode and
  model and a chat shell's remembered choice. Only the snapshots hold an account's content;
  the others are preferences and are left as they are. Nothing is written to
  `sessionStorage` or IndexedDB, and Alpine's `$persist` is not used. (This change adds two
  entries, neither holding anything of an account: the mark in `localStorage`, and a
  one-character note in the tab's `sessionStorage` between a sign-in sent and its answer.) Ways a page is shown again without
  the server: the back/forward cache (whole pages, Back and Forward); htmx's snapshots (a
  `popstate` inside pushed history); and the browser's HTTP cache, which with the
  back/forward cache off answered Back with a stored page only for the same cookie (signed
  out, every Back asked the server; as B, the pages A had fetched were asked from the server
  and B's own `/today` was shown with no request). That rests on `Vary: Cookie`, which
  Starlette's session middleware adds when the session was read through `request.session`
  (`starlette/middleware/sessions.py`); FastHTML adds `HX-Request` and
  `HX-History-Restore-Request`. Read on the rig: `/today`, `/tasks`, `/goals`,
  `/tasks/content` and `/api/sidebar/badges` each answered `Vary: HX-Request,
  HX-History-Restore-Request, Cookie`. A handler that took FastHTML's injected `session`
  parameter instead would not be marked and its answer would carry no `Cookie` in `Vary`
  (measured on a two-route app); none does today (read by grep, not pinned). Pinned for the
  landing, both ways (`tests/unit/adapters/test_root_landing.py`).
- **The mechanism.** `skuel.js` keeps a random mark in `localStorage` and passes a door when a
  document that holds a sign-in form is shown, when that form is sent, when the document
  that answers it loads (a note in the tab's `sessionStorage`) and when a link to the
  sign-out is followed: at a door it removes htmx's key and writes a new mark, the old one
  removed first. A page that loads where no mark is kept writes the first. A page the
  back/forward cache restores compares the mark with the one it loaded with and, when they
  differ or none is kept, hides itself and reloads; a restored page of no session (one that
  holds a sign-in form, or a password page the script names) is left as the browser shows
  it and passes no door. A page whose mark is no longer the mark
  sets `hx-history="false"` on its document: a tab that sees the mark change (`storage`
  event), a restored page on its way to its reload, the page a sign-out is followed from.
  The mark is 128 bits from `crypto.getRandomValues`.
  The doors are read from the page (a form's `action`, a link's `href`), so the script names
  three paths, the worker's three, held to the routes by the worker test's derivation, moved
  to `tests/helpers/session_doors.py` so both tests read one. What the documentation says of
  each piece is quoted in ADR-050's second amendment of the day, each quote read at its
  source: htmx's `hx-history` page and its 2.0.5 changelog, web.dev's back/forward cache
  article, WebKit's "Page Cache II" and WebKit bug 214361, MDN's `Clear-Site-Data` page.
- **The remedies measured and not built**, in both engines. *htmx keeping no snapshot*
  (`historyCacheSize` 0, or `hx-history="false"` on every page): the snapshot is closed, and
  Back and Forward in a filtered list ask the server twice (about 70 to 85 ms against 20 to
  40) and with no network change the address and leave the list as it was. *`no-store` on
  every page*: Firefox still restored A's list after the sign-out; Chrome did not, and lost
  the back/forward cache inside a session (two requests for each Back between two pages).
  *`Clear-Site-Data: "cache"` on the sign-out's answer* (the header confirmed sent): both
  engines still restored A's page. *Asking the server at each restore*: a request at every
  Back, and "someone is signed in" leaves A's page on B's screen.
- **Each rule and what holds it.** The walk is 34 cases an engine, each printed PASS or FAIL:
  19 ordinary flows and 15 rule cases. On `main`'s script the 19 ordinary cases and rule 5's
  two pass and the other 13 fail, in both engines (the two rule cases added in the review
  among them; of those, one fails on the first head pushed and the other passes there, as
  below); on this change 34 of 34 pass in each (about 20 minutes for the two engines).
  1. *After a sign-out the key holds nothing of the session, and no navigation shows a
     snapshot*: vitest (the key removed at each door, whatever the page does with the event);
     walked: the key absent after the sign-out; Back three times shows the sign-in page
     online and the offline page offline.
  2. *Once a session begins nothing of an earlier one is left, also when it ended without a
     sign-out*: walked five ways: B signs in after A's sign-out and presses Back four times;
     the same with the back/forward cache off, where the third Back is the `popstate` that
     showed A's list on `main` and now asks the server (`HX-History-Restore-Request`) and
     shows B's; a sign-in page left open signs B in over A's live session; A's session is
     revoked on the server, the next page lands on the sign-in page, B signs in; a tab A left
     open is used after B signed in and writes no snapshot; with the sign-in's answer held
     five seconds, a page A's tab loads meanwhile stops writing snapshots once B is signed
     in, and its Back does not show A's page; B goes Back four entries at once, into A's
     document at the entry before its push, and no snapshot of A is written.
  3. *Back and Forward inside a session are as they were*: walked, and able to fail: in a
     filtered list Back and Forward each show the list the learner left with 0 requests;
     between two pages each is a restore from the back/forward cache (`persisted` true) with
     0 requests; offline the filtered list's Back and Forward work; two tabs of one account,
     a wrong password then the right one from the sign-in page and from the landing form, a
     registration and a reload are the other ordinary cases of the first eight. Timed back to
     back on the prototype: 37, 33 and 14 ms with the change against 42, 34 and 12 ms without.
     Eleven more were added in the review (below): Back to each page of no session after a
     plain visit and after a refused attempt (the sign-in page, the registration page, the
     landing, the forgotten-password page, the reset-password page) shows its form, on
     screen; Back to the sign-in page a session was begun from shows what `main` shows (in
     both engines the browser asked the server again and was sent on to the landing); and
     after that Back and three times Forward, the snapshot and the mark are as they were and
     Back and Forward in the filtered list ask the server nothing.
  4. *A page restored after its session ended is reloaded; one restored while its session
     is live is not*: vitest (reload, hide and no more snapshots when the mark differs or is
     gone, none of the three when it is the same, none on a `pageshow` that restores nothing,
     reload on every restore where `localStorage` is refused or reads and does not write);
     walked: Forward in one tab after a sign-out in another shows
     the sign-in page; the sign-out followed with no network, then Back three times, shows
     the offline page each time; `localStorage` refused (a Firefox preference; in Chrome the
     page's `localStorage` made to throw by a script run before each document): each restore
     inside a session asks the server once, and Back after a sign-out shows the sign-in page.
  5. *The other keys, the static cache and #1923's rules are untouched*: vitest (four
     preference keys through each door); walked (the four keys as they were; the static
     cache holding at least what it held); #1923's walk run on this tree, unchanged: 16 PASS
     (its sixth rule read `skuel-v48-static` and `skuel-v48-runtime` as the caches left).
- **Red on old source, mutations, controls.** On `main`'s `skuel.js` 22 of the 34 vitest
  cases fail and the 12 that pass are the controls (nothing but a door is a door, nor the same
  path on another origin; a live session's page is not reloaded; a `pageshow` that restores
  nothing is left alone; the sign-in page a session was begun from is not reloaded; a
  restored page with a sign-in form, and one at each of the three password addresses, is
  left as it is; another key's `storage` event changes nothing; the mark's `storage` event
  removes no snapshot; no error where storage is refused). 71 mutations of
  the new lines: the first run of 33 killed 31, and the two survivors each named a case that
  could not fail (the refused-storage case read no error from jsdom; no case ran the script
  in a document already loaded); a third survivor, later, named a line that did nothing (a
  null check before `new URL`, removed); a fourth, in the review's fix, named a case not
  written (a sign-in's answer is taken once, also where no mark was kept). 71 of 71 are
  killed now, which is also each control failing once. Of the Python pins' 23 tests, 3 fail
  on `main`'s script (the door list, the htmx key, the password pages); each comparison is
  run against samples that must fail (a door added on the server, a door dropped from the
  script, a sign-in page that does not redirect, one on no layout, a sign-in path that is no
  form's action, htmx keeping its snapshots in `sessionStorage`, a password page that answers
  with a page of the app, a page of no session that no route answers, the auth builders
  reading who is signed in), and fifteen changes to the real tree are each caught (the
  script naming a signed-in page, or one no route answers, as a page of no session; the
  forgotten-password page answering with a page of the app; the auth builders reading who
  is signed in; each of the three
  pages no longer redirecting a signed-in reader; the layouts no longer loading the script;
  the landing form posting elsewhere while a button posts to the sign-in; a third route
  beginning a session; the script dropping a door, moving the sign-out, removing another
  key; the vendored htmx keeping its snapshots in `sessionStorage`; the landing no longer
  reading the session).
- **The walk can fail.** Each rule case fails on `main`'s script, as above. The cases that
  hold Back inside a session were run once against a script changed to reload on every
  restore, with htmx told to keep no snapshot: the filtered list's Back and Forward (a
  request each, `HX-History-Restore-Request`), Back between two pages (a request, no
  `persisted`), the two-tab case and the offline case each printed FAIL, in both engines.
  The first whole run on this change ended in a shell syntax error after both engines had
  printed 21 PASS, because the script was edited while it ran; it was run again whole on the
  first head pushed (21 PASS in each engine, exit 0), whole before each later push, and
  whole on the final tree (34 PASS in each, exit 0), with #1923's walk after it (16 PASS).
  The first whole run with the eleven added flows passed in Chrome and stopped in Firefox at
  its first sign-in: the walk's own wrong passwords, by then four an engine for one
  account, had locked that account (five in fifteen minutes). The two added refused
  sign-ins use a name that is no account, and the walk was run again whole.
  The guard for pages of no session fails both ways: with it removed, Back to each refused
  attempt prints FAIL in Firefox (the page hidden), and with every restored page taken for
  one of no session the rule cases that reload an earlier account's page print FAIL in both
  engines.
- **Found by the review, and fixed in this change.** Three findings on the first head pushed
  (`d9d6a7154`), each a way an earlier account's page could outlast the door. *A page loaded
  while a sign-in is unanswered.* The door was passed when the form was sent, before the
  server changed the session; a page another tab loaded as the earlier account before the
  answer took the new mark and was kept as the new session's. Walked with the sign-in's
  answer held five seconds: on that head, in both engines, A's tab went on writing snapshots
  and its Back showed A's page from the back/forward cache while B was signed in. The
  document that answers a sign-in now passes the door again. *A stale restored page could
  write a snapshot before its reload*, and so could the page a sign-out is followed from, on
  its way out: read in htmx (a `popstate` into a pushed entry saves the outgoing page
  first), not reproduced in either engine (the walk's case, Back four entries at once into
  such an entry, passes on that head too: the reload won each time); both pages now set
  `hx-history="false"` first, two lines, held by vitest. *A store that reads and does not
  write* (a full quota) kept the old mark through every door, so Back after a sign-out
  passed the comparison: the old mark is removed before the new one is written, and a page
  that finds no mark reloads. 11 of the 34 vitest cases fail on that head (7 for these
  three, 4 for the regression below).
  The second round, on `85897877c`, raised three narrower ones, items 9, 10 and 11 of the
  list below. For the third (a snapshot being written as a door is passed) a line was
  pushed (`c2b551c04`): the tab that sees the mark change removed the snapshots once more.
  The third round showed what that line cost: the `storage` event can reach a tab the
  browser had frozen long after the door, and the line would then remove the next session's
  snapshots, so Back in a filtered list would ask the server, and fail with no network. It
  is taken out, and a vitest case holds that the event removes nothing; the script is again
  byte for byte the one of `85897877c`. A fix for a reviewer's race that was never driven
  broke the owner's condition in a case that can happen; the walk had no frozen tab in it.
  The second finding showed a sentence of this change to be inexact (the first request
  after a session ended on the server "lands on the sign-in page": a JSON call does not),
  corrected in the ADR and `PWA_ARCHITECTURE.md`. The third round's other finding is the
  sign-out form of item 9. The fourth round, on `6e1ee6726`, raised two more, items 12 and
  13 of the list below, and the second led to the regression that follows.
- **A regression of this change, found in the review's fourth round and fixed.** A wrong
  password on the sign-in page, then the registration page, then Back: on `main` both
  engines show the sign-in form again; on every head of this change up to `6e1ee6726`
  Firefox showed a blank page. The page that answered the wrong password answered a POST;
  Firefox keeps such a page in its back/forward cache (Chrome does not); the registration
  page is a door, so the restored page found its mark changed, hid itself and called
  `location.reload()`, and Firefox held the reload behind its question whether to send the
  form again. The same for a refused registration, a refused password request and a
  refused reset, each followed by a page with a sign-in form and Back. It was not found by
  the walk: the eight ordinary flows had no Back to a page of no session in them. It was
  found by taking the fourth round's second finding (a reload replays a POST) to the flows a
  learner takes. The fix: a restored page of no session is left as the browser shows it. A
  page that holds a sign-in form is one (the pin already held that each sends a signed-in
  reader on); the three password addresses are the others, named in the script and held
  by a new check (their handlers answer only with a page `AuthComponents` builds or a
  redirect, and that module does not read who is signed in). Such a page passes no door when
  restored, so going Back to the sign-in page while signed in costs the session nothing.
  The five refused-attempt cases print FAIL in Firefox on `6e1ee6726`'s script and PASS on
  `main`'s and on this change's, in both engines. One push past the four review rounds
  was ruled for this fix alone (2026-12-25), with a fifth round on it.
- **Browsers.** Run: headless Chrome 159.0.8154.112 and headless Firefox 162.0.2 on Linux, on
  `http://localhost`. Not run: Safari (WebKit) on any device, any mobile browser, https, a
  hardware Back gesture, an installed PWA window, "reopen closed tab" and a session restored
  after a browser restart. For WebKit what is known is its own description of `pageshow`
  ("also fired when pages are restored from the Page Cache", with `persisted`), read at its
  source and quoted in the ADR. Claims gathered in the review and not read at their source are
  in no tracked text: what each Chrome and Firefox version does with `Clear-Site-Data:
  "cache"`, WebKit's treatment of `no-store` pages over https, and the HTML specification on
  traversals inside one document. The first person to use SKUEL on an iPhone should walk
  four steps, with two accounts, and again from the installed app:
  1. Sign in as the first account. Open Tasks, set the Priority filter, open one task's page.
     Swipe or press Back, then Forward: the filtered list and the task's page, at once, as
     they were.
  2. Sign out. Go Back three times: the sign-in page each time, never the first account's
     list or task. Turn airplane mode on and go Back again: the "You're offline" page.
  3. Turn airplane mode off and sign in as the second account. Go Back until there is no
     more history: never anything of the first account.
  4. As the second account repeat step 1: Back and Forward show the second account's own
     list and page, at once.
- **What it costs the signed-in account.** Online, nothing measured: Back and Forward make
  the requests they made (none) in the time they took. A sign-in page shown removes the
  snapshots, so after a sign-out and a sign-in the first Back into a pushed address asks the
  server. Where `localStorage` is refused, or reads and does not write, every restore from
  the back/forward cache is a reload (a page of no session aside). The first page loaded
  after this script arrives
  removes the snapshots once, there being no mark yet. A learner who signs in again in one tab while another tab is open: the open tab
  stops writing snapshots until it is next loaded, and its Back inside a filtered list asks
  the server.
- **Found and not fixed.**
  1. *A sign-out followed with no network signs nobody out.* The link is a `GET` navigation;
     offline the worker answers with the offline page and the server never hears it. The
     snapshots are removed and Back shows the offline page, and when the network returns that
     browser is still signed in. Beside "the sign-out is a `GET`" (#1923's item 3): a
     decision of its own.
  2. *A session that ended only on the server, with no request since.* The browser has not
     been told, so Back restores what it holds until the first page navigation or htmx
     request, which lands on the sign-in page. Closing it needs a request at each Back.
     Accepted.
  3. *A tab left open across the next account's sign-in* shows the earlier account's page
     until it is next loaded, and a filter used in it shows the new account's list inside
     the earlier account's page shell. It writes no snapshot. Not reloaded, by ruling: text
     being typed in a tab would be lost whenever a learner signs in again elsewhere.
  4. *One frame in Chrome.* The page is hidden before the reload is asked for; with the
     answer held 1.5 seconds Chrome painted one frame of the old page before the blank one in
     5 runs of 6 (1 to 2 ms apart), Firefox none. Hiding at `pagehide` was not tried, by
     ruling.
  5. *Firefox restores the `no-store` sign-in page from its back/forward cache over http.*
     Nothing of an account is on that page. Not run over https.
  6. *After Forward into a filtered list the Priority select reads "All"* while the list is
     the filtered one (on `main` too, both engines): htmx's snapshot holds the markup, not
     the select's chosen value.
  7. *Reopening a closed tab and restoring a session after a restart* were not driven, nor
     whether a background tab the browser has frozen is given the `storage` event when it
     wakes (an open tab was, in both engines).
  8. *The `Vary: Cookie` that keeps the HTTP cache to one account* is Starlette's, added only
     when the session is read through `request.session`. No handler takes FastHTML's
     `session` parameter today; nothing fails if one starts to.
  9. *A page still on its way when a door is passed* (raised in the review, in two forms;
     read, not driven). The mark is read when a page loads and does not say which session
     the server rendered the page for. A page one tab asked for as the signed-in account and
     parsed only after another tab's sign-out has reached the sign-in page, or only after
     the answer of a sign-in posted over that session has loaded, loads under the new mark:
     it shows that account's page, as a tab left open does, and Back to it is not reloaded
     until the next door. It needs a navigation in one tab in flight across the other tab's
     whole round trip. Closing it from the page: keep the time of the last door beside the
     mark and treat a page whose navigation began before it
     (`performance.timeOrigin`) as one whose mark has changed; not built, because it stores
     a time, and what each engine reports as a navigation's start was not measured. Closing
     it from the server: a value in each page that says which session rendered it, which is
     a change to what the server sends. *The same sign-in
     answered with a download* (raised in the review; read, not run): a sign-in returns its
     reader to the address they asked for, `local_return_path` admits any path on this site,
     and `/ui/analytics/download` answers with an attachment, so the sign-in page stays and
     the door at the answer is passed only by the next page that tab loads; until then a page
     another tab loaded while the sign-in was unanswered is taken for the new session's.
  10. *A JSON call answered 401 is not a door* (raised in the review; read, not run). After a
      session ended on the server, `SKUEL.getJson` and `SKUEL.postJson` show the 401 as an
      error, and so do the pages' own `fetch` calls (two in `static/js/explore-reading.js`,
      four in scripts written by Python); Back then restores what the browser holds, as in
      item 2, until a page navigation or an htmx request (whose 401 the script answers by
      going to the sign-in page). Making a 401 a door in every caller is a small change of
      its own; in the shared helpers alone it would hold for some calls and not others.
  11. *A snapshot being written as a door is passed* (raised in the review; read, not
      driven). htmx reads its store, builds the snapshot and writes the store back; a tab
      left open that is doing so in the milliseconds in which another tab passes a door can
      write after the removal, and the `storage` event that stops it comes after. It needs a
      push in one tab within milliseconds of a door in another. Removing the snapshots at
      that event was built and taken out (above). Refusing a snapshot by the mark it was
      written under needs htmx's own store wrapped, which is patching htmx.
  12. *Back inside a pushed list, in a tab left open across a sign-out, changes the address
      and leaves the list* (raised in the review; read, not driven). The snapshots are gone,
      so htmx asks the server, which answers 401; the vendored htmx reports a failed
      history-miss load as `htmx:historyCacheMissLoadError`, not `htmx:responseError`, and
      the script's 401 handler hears only the second. Nothing is shown that was not already
      on that tab's screen. Hearing the first event too and going to the sign-in page is a
      handful of lines in `static/js/skuel.js`, and would also take a tab left open off the
      earlier account's page at its first Back.
  13. Fixed in #1925 ([§ No signed-in page answers a POST with a whole document, measured](#no-signed-in-page-answers-a-post-with-a-whole-document-measured-2026-12-26-1925)):
      *A signed-in page that answered a POST, restored after its session ended, is hidden
      behind the browser's resend question in Firefox* (raised in the review as "reload
      replays a POST"). The forms sent without htmx that can answer with a full page, read
      from source: no session (`/login/submit`, `/register/submit`, `/forgot-password`,
      `/reset-password/submit`), now left as they are, the first four walked; signed in:
      `/lifepath/vision` when the vision cannot be saved, `/lifepath/designate` when the
      designation is refused, `/activity-reports/for` when the period is refused
      (`/api/invoices` answers JSON; the pathways filter is sent by htmx). Measured: Firefox
      restores a page that answered a POST from its back/forward cache and Chrome does not
      (Chrome shows its own "Confirm Form Resubmission" page, or the kept answer, as on
      `main`). So in Firefox a stale one of the three signed-in pages is hidden and its
      reload waits behind the question: nothing of the account is shown; yes sends the
      earlier account's form under the session that is live now (the CSRF check was not
      read for that case), no leaves the page blank. Not driven: none of the three was made
      to fail on the rig. A fresh `GET` of the same address in place of the reload would end
      the question for every such page; it changes how every stale page is reloaded, so it
      is a change of its own. One page of no session is still reloaded: the card
      `/login/submit` answers with when the sign-in itself throws holds no sign-in form.
      Driven afterwards, for #1925, on `3a1582324`, at seven refused forms in both engines:
      in Firefox the restored page is hidden and stays behind the browser's question. The
      CSRF token is the browser's and the same through every sign-in, and the server accepts the
      earlier account's form sent again under the next session: yes to the question showed
      the earlier account's text and its refusal to the next account at the forms that take
      text, and at the period report it wrote a report into the next account, the refusal
      the earlier account met not holding for the next. Chrome's own page stands where
      Firefox asks, and its reload sends the same. The fifteen signed-in doors are the three
      named above and the create and edit forms of the six Activity Domains, which the list
      above left out. A GET of the same address in place of the reload was measured while
      this change was built and not run again: it ends the question, and fails two rule
      cases in Firefox (Back after a sign-out pressed with no network shows the account's
      page; Back four entries at once lands on another entry). The remedy is that no
      signed-in page answers a POST with a document.
  14. Fixed in #1925 for what a form sent ([§ No signed-in page answers a POST with a whole document, measured](#no-signed-in-page-answers-a-post-with-a-whole-document-measured-2026-12-26-1925); what is typed and never sent is its
      item 1): *Chrome puts what the earlier account typed back into the form, at the entry
      of the form's own page.* Measured on the script before this change and on this
      change's, a refused life-path vision: Back to the entry of the POST is Chrome's own
      page and shows nothing; Back to the entry of the form asks the server once, as the
      next account, and the field holds the earlier account's text, with no banner. Read in
      this change's review as Chrome's HTTP cache answering with no request ("the kept
      answer" in item 13); the request log says otherwise, and `Vary: Cookie` has no part in
      it. Not the back/forward cache and not htmx's snapshots.
  15. *A sign-in the browser sends again* (a refused sign-in's answer refreshed and
      confirmed) *passes no door*: no `submit` event, and the tab's note was taken by the
      refused answer. Read, not driven. Two lines: a document at a sign-in address leaves
      the note when it loads.
  16. *A signed-in reader who follows a link on another site to the landing loses the
      session's snapshots* (measured, both engines): the session cookie is
      `SameSite=Strict`, the server shows the sign-in form, and the script takes it for a
      door; Back in a filtered list then asks the server once, and fails offline. On the
      script before this change the reader is shown the same form and keeps the snapshots.
      Remedy on the server: a same-site hop when the page is asked for from another site
      with no session.

**Lesson:** a check that says "no error" has to read where the errors go. jsdom hands a
listener's exception to its console and `dispatchEvent` returns normally, so a case that
asserted the door "does not throw" where storage is refused passed with the guard removed;
the mutation run found it, and the case now reads jsdom's error list.

## No signed-in page answers a POST with a whole document, measured (2026-12-26, #1925)

`main` was at `3a1582324`. A security fix built after #1924, whose review found that a
signed-in page that answered a POST is kept in the tab's history and can be sent again
under the next account (its item 13), and did not close it. The rule: no door a signed-in
browser's form posts to answers the POST with a whole document. Two things were decided
for the owner while the arc ran, and are his to reverse: all fifteen doors are changed in
this one change, and a browser with scripting off is answered a redirect and loses what it
typed when its form is refused (below). No context field, no statement, no model and no
script changes; `static/js/skuel.js`, the worker and the CSRF check are as they were.

- **The leftover, as measured.** The composed app on `http://localhost`, over a throwaway
  test-container graph with two seeded accounts, in headless Chrome 159 and headless Firefox
  162, the handlers and forms of `3a1582324` served to this change's own walk. A sends a form
  the door refuses; the door answers with a page (the form again, A's text in it, the reason
  above it). A signs out by the navbar link, B signs in on the page the sign-out landed on,
  and goes Back. Walked at seven forms (the life-path vision, task create, task edit, goal
  create, the report page's Regenerate, the period prompt's Generate, the designation), each
  in both engines:
  1. *Firefox* asks at the second Back whether to send the form again ("To display this
     page, Firefox must send information that will repeat any action…"). Yes sends A's form
     under B's session and the server accepts it: the CSRF token is the browser's cookie and
     is the same through every sign-in. The vision, the task and the goal answered 200 with
     A's text and its refusal on B's screen; the designation 200 with A's refusal; the task
     edit 404 (the task is not B's); the report 302, **and a report was generated in B's
     account**: the refusal A met (a report made within the hour) does not hold for B.
  2. *Chrome* shows its own "Confirm Form Resubmission" page (`ERR_CACHE_MISS`) at the second
     Back and asks the server nothing; a reload of that page sends the form again, with the
     same answers as Firefox's yes at each form.
  3. With the back/forward cache off (vision and task create) Chrome did the same. Firefox
     showed its own "Document Expired" page at the second Back; its reload raised the
     question, and yes sent the form as above. Left alone, the third Back was the form's
     page, asked from the server as B, with A's text put back in the field.
- **What #1924's section recorded, and what was measured here.** Its item 13 says Chrome
  shows "its own "Confirm Form Resubmission" page, or the kept answer"; the kept answer was
  read in its review as Chrome's HTTP cache answering Back with no request, for the next
  account. #1924's own case for a refused vision was run again in Chrome, on the script
  before #1924 and on #1924's, with the server's request log read beside each step. At the
  entry of the POST Chrome shows its own page to B and nothing of A. At the entry of the
  form's GET the server is asked once (`GET /lifepath/vision -> 200`, as B), the field holds
  A's text and no banner is shown: Chrome puts a form's values back when it shows a page
  again. The same with both scripts. Chrome does show the kept answer of a POST with no
  request, to the account that sent it (Forward onto the entry inside A's session, walked
  here); it was not shown to the next account in any run.
- **The census.** Read from the routes the application registers, by the signature FastHTML
  holds for each (the read `tests/unit/adapters/test_route_handler_returns.py` already
  makes): 850 HTTP routes, 612 registered for an unsafe method; on `3a1582324` 104 of those
  declared a return that admits `HtmlDocument`: 87 are pages registered for GET and POST by
  FastHTML's default, and 17 were registered for no GET: the fifteen doors of this change
  (`/lifepath/vision`, `/lifepath/designate`, `/activity-reports/for`, and `/{domain}/create`
  and `/{domain}/edit` of the six Activity Domains) and the two that begin a session
  (`/login/submit`, `/register/submit`). On this change: 89, 87 and 2. From the other side,
  on `3a1582324`, every `Form(` in `ui/` and `adapters/inbound/` read by hand: 86, of which
  26 are sent as a plain POST, 45 by htmx to an unsafe method, 3 by htmx as GET, 11 are GET
  forms or have no method, and one carried both. What the read cannot see is said at the
  pin.
- **The mechanism.** Nothing new is built: each form is sent by htmx, with attributes on the
  form itself, and each door answers with what the app and FastHTML already have.
  - *The form* carries `hx-post` to its own `action`, an `hx-target` that holds the form and
    its banner (the vision form itself; `#activity-form` on the twelve Activity forms, which
    `render_activity_form_block` renders around the banner and the form; the period block,
    `[data-report-period]`, for the report; the recommendations block,
    `#lifepath-recommendations`, for the designation),
    `hx-disabled-elt="find button[type=submit]"`, and on the vision form and the Activity
    forms `hx-swap="outerHTML show:window:top"`, so the reason is on screen, where the page
    that used to answer loaded (htmx: "You may also use `window:top` and `window:bottom` to scroll
    to the top and bottom of the current window"). An Activity form adds
    `hx-disinherit="*"` (htmx: "all attribute inheritance for this element will be
    disabled"), because it hosts pickers that send their own requests; each picker already
    carries its own `hx-target`. `method` and `action` stay.
  - *A refusal* is `refuse_unavailable(the form again, error)`: the refusal's own status
    (400, 404, 422, 500, 503) and `X-SKUEL-Refusal: rendered`, which the script's existing
    `htmx:beforeSwap` listener swaps in. The form again holds what was typed and the reason.
  - *A write* is FastHTML's `Redirect(landing)` ("Use HTMX or Starlette RedirectResponse as
    required to redirect to `loc`"): `HX-Redirect` and an empty 200 to htmx, a 303 to any
    other sender. The landings are unchanged.
  - *A POST htmx did not send* (a browser with scripting off; a hand-made request) gets a
    303 and no body from the same `Redirect`: a write lands where it lands; a refusal goes
    back to the form's own GET address, which holds no typed text and no reason; a missing
    or foreign uid on edit goes to the edit page's address, which answers as it does to any
    GET. `HX-Request` is the only thing that tells the two senders apart, read where each
    handler branches; no helper was added.
  - *The types.* `Redirect` is added to the local FastHTML stubs (`typings/`), held to the
    installed class by `tests/unit/test_fasthtml_stubs.py`; each door declares
    `FtResponse | Redirect`.
- **What changed at the doors besides.** A refusal that was a page answered 200; it now
  answers its own status. The report door's refusals to anything but the cooldown were plain
  text (400 for an unknown period, 503 where no generator is wired, 500 on a failure); an
  unknown period is now its banner (400), no generator the period prompt with its note (500),
  a failure the prompt at the failure's own status, and a report made answers 303 where it
  answered 302. The Activity pages' heading sits outside the block the swap replaces.
- **Each rule and what holds it.**
  1. *No POST of a signed-in form is answered with a document that holds anything of the
     account or anything typed.* `tests/integration/routes/test_no_post_answers_a_document.py`
     on the composed app, at all fifteen doors: a plain POST refused and a plain POST that
     writes are each a 303 with an empty body; the form's page after a refused plain POST
     holds nothing that was sent; no session is 401 and no token 403, neither a page; a
     foreign uid on edit is a 404 fragment to htmx and a 303 otherwise. The pin (below)
     holds the next door.
  2. *After A's form is refused, A signs out and B signs in on the same browser, Back shows
     nothing A sent, raises no question, and nothing B can press sends A's text under B's
     session.* The walk's nine rule cases an engine: the seven forms, and the vision and
     task create again with the back/forward cache off. Each asserts over four Backs and a
     Forward that no step raises the browser's question or its own page, that no POST
     reaches the door under B's session (read from the server's request log), and that the
     text A sent and was refused, and the refusal's reason, are never on B's screen. **What
     A typed and never sent is not asserted** (item 1 below).
  3. *A refusal serves the learner as before, and a write lands where it landed.* The same
     integration file (an htmx refusal is a fragment at the refusal's status that holds the
     reason and every typed value; an htmx write is `HX-Redirect` to the landing it had), the
     unit tests of each door and form, and the walk's ordinary cases (below).
  4. *#1924's and #1923's rules hold.* Both walks were run whole on this tree: #1924's passes 34 cases of 34 in each engine
     and #1923's 16 of 16.
- **What a learner sees, walked.** Four ordinary cases at six forms, in both engines, on
  `3a1582324` and on this change; six cases of the swap, the double click, two cards
  pressed in succession, the choice buttons and scripting off on this change; the
  measurements on both.
  - *Refused, corrected, sent; and sent validly:* the same on both sources at every form:
    the reason beside the form, what was typed still in it, the landing after.
  - *After a refusal the form still works in place* (this change): Alpine's validator
    answers the swapped form (an empty required title asks the server nothing), each picker
    is alive, the submit button is enabled again, a second refusal and then a valid send
    work, and the reason's first line is in view. On the goal form the parent-goal picker
    was used after a refusal: a goal was found by a word of its title, the search went to
    the picker's own list, the form and its banner stayed, and the goal picked was the one
    the form then sent; what is typed in the search box is in no form's body. On the report page a
    refused Regenerate puts the period prompt in the period's block, the prompt's own form
    is refused in place, and once the hour has passed it makes the report. A refused
    designation's answer replaces the recommendations block with its reason and the way
    back, as the page that used to answer held; the link reads the recommendations again,
    and a choice made there lands (below, the review's first find).
  - *Refused, then Back, then Forward.* Before: Back was the form's page, asked from the
    server, the typed text put back by the browser; Forward was the refused answer in
    Chrome and Firefox's "Document Expired" page at the four typed forms. Now a refusal
    adds no history entry: Back is the page before the form, and Forward is the form's page
    from the back/forward cache as it was left (the reason and the text).
  - *Reload after a refusal.* Before: Firefox asked whether to send the form again and
    Chrome's reload sent it. Now the reload is a GET of the form's page: a fresh form, the
    refused text gone.
  - *A double click on the submit button* (two clicks 120 ms apart, the server's answers
    held 700 ms). Before: two POSTs and two tasks in both engines. Now: one POST and one
    task; `hx-disabled-elt` is what the app's other htmx forms use.
  - *Sent with no network.* Before: the browser's own error page in place of the form;
    Back from it was the form with its text in Firefox and the page before the form in
    Chrome. Now: the form stays as it is with the text in it, the button is enabled again, and the
    script's existing `htmx:sendError` listener tells assistive technology "Network error.
    Please check your connection." for three seconds; nothing is shown to the eye (item 5).
  - *Sent after the session ended on the server.* Before: a page reading "Authentication
    required" (401), and Back went to the sign-in page. Now: #1924's script hears the 401
    and goes to the sign-in page with the form's address to return to. The typed text is
    lost in both, in both engines.
  - *Scripting off* (Chrome): a refused plain POST is a 303 back to the form's page, with no
    text and no reason; a valid one lands. The vision page shows the saved vision, as it
    does on any GET.
  - *375 px, light and dark:* a refused vision form and a refused task form, looked at: the
    heading, the reason and the kept text are in view and the page does not scroll
    sideways. The task form's reason is Pydantic's own text, whose address runs past the
    banner's edge (the same banner and text as before; not shot on old source).
- **The picker's search, found by the walk and fixed here.** The shared picker (every form
  that picks a task, goal, habit, event, choice or principle by its title) sent
  `q=undefined` whatever was typed, on `3a1582324`: its `hx-vals` read `this.value`, and the
  vendored htmx 1.9 evaluates a `js:` value as a bare function
  (`Function("return (" + str + ")")()`), with the window as `this`. So a picker listed
  only titles holding that word. htmx: "If you wish for `hx-vals` to evaluate the values
  given, you can prefix the values with `javascript:` or `js:`", with the example
  `js:{myVal: calculateValue()}`: the value is now an expression that reads the box, found
  by the list it controls (`aria-controls`), written with `js_literal`. The box takes no
  `id`: FastHTML names an input after its id, and a named box would be in the form's body.
  `tests/unit/test_entity_picker.py` holds the expression and that the box has neither;
  the walk's picker case finds a goal by a word of its title in both engines.
- **The pin.** `test_no_post_only_route_declares_a_whole_document`, beside the return pin
  whose read it shares: a route registered for an unsafe method and not for GET declares no
  `HtmlDocument`. The exceptions are derived, not listed: the doors that begin a session,
  from `tests/helpers/session_doors.py`. Its limit is stated where it is defined: it reads
  the annotation, so a POST-only handler annotated `FT` passes it (FastHTML wraps a returned
  `FT` in a document when the request carries no `HX-Request`), and such a door is held by
  its own tests. Its control plants a POST-only document, a document-or-fragment union and a
  GET page, and finds the first two. Whether it earns its place: FastHTML does not refuse a
  page from a POST route, and says nothing against one; the pin stands between no developer
  and the library (a page route registered for GET is untouched); without it the rule for
  "every door" is held only for the fifteen that exist.
- **Red on old source, controls.** On `3a1582324`: the pin names the fifteen doors; the new
  integration file fails 54 of its 144 cases; two of the picker's four new unit cases fail;
  the walk's rule cases fail nine of nine in each engine
  (and its ordinary cases pass, but for Firefox's own page on Forward, above). The walk's
  rule cases can fail for each reason they assert: on old source Firefox's fail on the
  question and the POST, Chrome's on its own page and the POST, and both on A's text at the
  typed forms.
- **Found by the review and fixed here.** The first build of this change put a refused
  designation's reason in the card that was pressed and left the page as it was. A
  designation is stored before its alignment is calculated (`designate_and_calculate`), so
  a later step refused left "Your current path" naming the path the choice had replaced.
  The answer now replaces the recommendations block with the reason and the way back, what
  the page that used to answer held, and the link reads the recommendations again. Held on
  the composed app with the alignment step made to fail after the write
  (`test_a_choice_stored_and_then_refused_leaves_no_earlier_path_on_screen`): the answer
  holds no card and no current path, and the page read again names the path chosen. In a
  browser the walk drives a choice refused before any write (a path that is none); the
  stored-then-refused order is held by that integration case, not walked.
  The review's second round found the same form again: each card's form disabled only its
  own button, so a second card pressed while the first choice was pending sent a second
  POST, and either answer could take the screen. Measured in both engines, the answers
  held 700 ms and the second press 120 ms after the first: with both choices valid, on
  `3a1582324` and on that build alike, two POSTs reach the door, the screen ends on the
  alignment page and the second is the current path; with the second refused, `3a1582324`
  ends on the second's refusal page, and that build on the alignment page of the first,
  the second's reason never shown. The card form's `hx-disabled-elt` now names every
  choice button of the block (read at source: the vendored htmx resolves it with
  `querySelectorAll`): the second button is disabled at its click and one POST reaches the
  door. No button is left disabled on a page the learner can still use: after a send with
  no network, after a refusal and its way back, and on Back after a choice (walked, both
  engines).
- **The remedies measured and not built**, both engines.
  - *A redirect after a refusal that carries the text back* (the form sent as a plain POST,
    the refusal a 303 to the form's page): the typed text has to be kept somewhere to be
    shown again (the session, a cookie or the address), and on the rig's version Chrome's
    third Back showed A's text to B. Not built.
  - *The CSRF token changed where a session begins and ends*, on the rig only. It closes
    the resend: the form sent again under B's session is refused 403 in both engines, and no
    report is written. It does not end Firefox's question or Chrome's page, and does not
    reach what a browser puts back in a form (item 1). Every sender reads the cookie when it
    sends (read at source, not driven for each: the htmx header hook, the `submit` listener
    that refreshes a form's hidden input, `SKUEL.csrf()`), so a tab left open would send
    the new token. It is a second lock on the same door; it changes the cookie's life and
    is not this change. Ruled by the owner on 2026-12-26: a small change of its own, after
    this arc's rows.
  - *`autocomplete="off"` on the forms*: see item 1.
- **Browsers.** Run: headless Chrome 159.0.8154.112 and headless Firefox 162.0.2 on Linux,
  on `http://localhost`. Not run: Safari, any phone, a browser with a person at it (Chrome's
  reload of its "Confirm Form Resubmission" page asks a person first; the driver's reload is
  not asked).
  By hand on an iPhone (Safari, then the installed app), with two accounts:
  1. Sign in as the first account. Open Life Path, Vision; type nine characters and send:
     the reason shows above the form, the text is still in it, the page did not reload.
     Open Tasks, New Task; type a title, give a due date in the past and send: the same.
  2. Sign out. On the page the sign-out lands on, sign in as the second account.
  3. Go Back until there is no more Back, then Forward: never the first account's text or
     its refusal, and never a question about sending a form again.
  4. As the second account send a valid vision and a valid task: each lands where it did.
- **What it costs the signed-in account.** A reload after a refusal starts the form again
  (the browser used to offer to send it again). Back after a refusal is the page before
  the form, and Forward brings the form back with its text. A browser with scripting off
  loses what it typed when its form is refused (item 2). Nothing else measured: the same
  requests on a valid send, one request for a refusal where the page answered one.
- **Counts.** On the pushed tree: the walk, one command, 50 cases in Chrome and 47 in Firefox
  (the two scripting-off cases and the screenshots are Chrome's), all passing; the same walk
  on `3a1582324`, 40 cases an engine: Chrome 31 pass and 9 fail (the nine rule cases),
  Firefox 27 pass and 13 fail (the nine, and Forward after a refusal at the four typed
  forms, which is Firefox's "Document Expired" page there, `about:neterror?e=notCached`).
  The walk's old-source mode passes only on exactly that: every rule case failing, those
  four failing in Firefox, and nothing else. Unit tier 21306 passed, 2 xfailed, run whole
  before the review's last fix, which adds one assertion to a case; the integration tier,
  run whole before the review's fixes, 6653 passed, 10 xfailed (the new file was 143 cases
  then and is 144); vitest 253 passed in 25 files. That integration run was on the laptop
  at the FULL tier, where the 17 cases CI skips run against a provider, and where the new
  file's valid vision sends and report generations reached one (item 7 below).
- **Found and not fixed.**
  1. *What a learner typed and never sent can be shown to the next account* (fixed in
     #1926, [§ measured](#what-an-account-typed-and-did-not-send-is-not-put-back-for-the-next-account-measured-2026-12-27-1926)). A browser puts
     a form's values back when it shows the page again. Measured on `3a1582324`: Firefox as
     it ships, and Chrome and Firefox with the back/forward cache off, show text A typed
     into the vision or the task form and did not send in B's form after the sign-out and
     sign-in. On this change one case is left of those driven: A is refused, types on,
     signs out; in Chrome with the back/forward cache off B's Back to the form shows what A
     typed after the refusal. `autocomplete="off"` on the form closed every case driven, in
     both engines with the cache on and off; the HTML Standard: "When an element's autofill
     field name is "off", the user agent should not remember the control's data, and should
     not offer past values to the user. In addition, when an element's autofill field name
     is "off", values are reset when reactivating a document." It also stops a browser
     offering a learner their own earlier entries, on every form it is put on. Ruled by the
     owner on 2026-12-26: this gets a fix of its own, next after this change, that clears
     put-back values only when a page is shown under a different session than the one it
     was last shown under, so a learner's own Back keeps their text; `autocomplete="off"`
     is built in its place only if that does not hold in both engines.
  2. *A browser with scripting off loses what it typed when its form is refused*, and is
     told no reason: the 303 above. The alternative keeps a document as the answer to a
     POST. With scripting off a task's detail page loads none of its content
     (measured on `3a1582324`), so such a browser is served little as it is.
  3. *The 87 page routes registered for GET and POST* answer a hand-made POST with the page,
     with no CSRF check. No form sends one, and nothing is written.
  4. *The report door's plain refusal lands on the reports page*, not on the report it was
     pressed from: a plain POST carries no address to go back to but the `Referer`.
  5. *A send that fails for want of a network shows nothing to the eye* on any htmx form:
     the announcement is in the live region only. Where the page used to answer, the
     browser's own error page said so. Raised again by the review, which adds: a refusal
     corrected and sent again with no network leaves the earlier refusal's banner on
     screen, over a form that was not sent. The remedy is a visible sign in the script's
     one `htmx:sendError` listener, for every htmx form; a change of its own.
  6. *A POST-only handler annotated `FT`* answers a hand-made plain POST with a document
     FastHTML wraps around the fragment. The 45 forms sent by htmx alone carry no `method`,
     so no browser sends their doors a plain POST.
  7. *Three of the review's last round, in the tests alone* (each fixed in #1926). The new
     integration file's fixture left the composed app's LLM service and chat port in place,
     so at the FULL tier its valid vision sends and report generations called a provider.
     The unit pin on documents answering a POST skipped a route registered for an unsafe
     method beside HEAD or OPTIONS and not GET (counted: no route is). Two comparisons in
     the integration file named the principles segment by a literal.

**Lesson:** a remedy for "the browser kept the answer" is measured at each entry of the
tab's history, with the server's request log beside it. Three things answer Back at a form
(the kept answer of a POST, a fresh GET with the fields put back, the back/forward cache),
they look alike on the screen, and only the log tells which one is being fixed.

## What an account typed and did not send is not put back for the next account, measured (2026-12-27, #1926)

`main` was at `6e1a65de6`. A security fix built after #1925, whose section recorded this as
found and not fixed (its item 1) with the owner's ruling of 2026-12-26: a fix of its own,
which acts only when a page is shown under a different session than the one it was last
shown under, so that a learner's own Back keeps their text. The rule: after the session
changes hands, no page the next account reaches by Back, Forward, a reload or any other step
through the tab's history shows in a form control a value the earlier account typed or chose
and did not send, not even for a moment; inside one session nothing changes. No context
field, no statement, no model and no server code changes; `static/js/skuel.js` is the one
source file edited, and `CACHE_VERSION` is bumped (`skuel-v49`) because the script is
precached. One thing was decided for the owner while the arc ran, and is his to reverse: on
an engine with no Navigation API a page built from history is asked for again every time,
inside one session too (below).

- **The leftover, as measured.** The composed app on `http://localhost`, over a throwaway
  test-container graph with two seeded accounts, in headless Chrome 159.0.8154.112 and
  headless Firefox 162.0.2, each with the back/forward cache on and off, `6e1a65de6`'s script
  served to this change's own walk. A types into a form and does not send it, follows a link,
  signs out by the navbar link; B signs in on the page that follows and presses Back three
  times. Counted: the form controls of B's page that hold a value A typed or chose.
  1. *Chrome with the cache off*: 11 at the life-path vision page (a text input, a textarea,
     a checkbox, a radio, a select and a multiple select, inside the form and outside any
     form), 6 at the task form, 1 at the search page (a checkbox outside any form).
  2. *Firefox, with the cache on and off*: 13, 6 and 1. The 13 and the 6 include hidden
     inputs, one of them the task form's goal picker holding the uid of A's goal. With the
     cache on the values arrive through the reload #1924 added: Firefox puts an entry's
     values back on a reload.
  3. *Chrome with the cache on*: none. The restored page is reloaded (#1924), and Chrome puts
     nothing back on a reload.
  4. A password, a file and editable text were never put back into a page built again, in
     either engine.
  Where the values come from: the browser keeps them with the tab's history entry, not with
  the document, and puts them back into any document it builds for that entry. Chrome does
  so after the parser has finished and before `pageshow`, Firefox as the parser creates each
  control (read in the source: Chromium `Document::SetParsingState` and
  `FormController::ScheduleRestore`; Gecko `nsContentUtils::GenerateStateKey`; and seen in
  the walk's timeline).
- **What was built.** A page the browser builds from the tab's history (its navigation
  timing says `back_forward` or `reload`) for an entry that was last shown under another
  mark is hidden as the script runs in the head, and at `DOMContentLoaded` asks for itself
  again with `location.replace` (its origin, path and query): a new navigation, whose entry
  holds none of the old one's values. The tab remembers the mark each of its entries was
  last shown under, in its `sessionStorage`: one item an entry, named by the Navigation
  API's key for the entry and holding the mark, nothing of the account and nothing typed,
  kept until a door is passed in the tab or the tab is closed; a second item, written
  before the ask and removed by the next document, names the entry asked for by key and
  id, so that the answer is told from the old entry loaded again. The check reads the mark
  the document found, before any door of its own. The mechanism
  and what each engine was seen to do are in
  [PWA Architecture § The page's own memory follows the account](../../architecture/PWA_ARCHITECTURE.md#the-pages-own-memory-follows-the-account);
  what the HTML Standard and MDN say, and the mechanisms weighed, in
  [ADR-050](../../decisions/ADR-050-pwa-mobile-strategy.md), amendment of 2026-12-26.
- **The rules, and what holds each.** The walk is one command: the composed app over its own
  throwaway graph, two seeded accounts, 22 cases in each engine with the back/forward cache
  off and on (88 runs), exit 0 only when every one passes.
  1. *After the session changes hands, nothing A typed or chose is in a control of B's
     page.* Driven in both engines, cache off and on. A fills the vision page's own box and
     a block of controls the rig adds to that page, of the kinds no page of the app holds,
     inside the form and outside any form (24 values: text, textarea, checkbox, radio,
     select, multiple select, hidden, password, editable text; a file input is there and a
     script cannot fill one), and B presses Back three times, Forward, Back, and reloads;
     the task form with its hidden goal picker; the search page, whose controls are in no
     form; an address with a fragment, reached three entries back at once and then reloaded
     by a script; A refused by the form's fragment and typing on (the case #1925 left); the
     hands changing in a second tab, and the first tab then reloaded, reloaded by a script,
     and gone Back to; A signing in again after B and going Back to its own page (asked for
     again: its entries are of an earlier mark); B going Back before the page that answers
     its sign-in has come, so that A's page, built from history, is the document that
     answers the sign-in (the review's first find, below). Each step: no control holds a
     value the browser put back or a value of A's, the page is B's own and not hidden. On `6e1a65de6`'s script the same
     cases fail where the browser puts values back: in Chrome with the cache off (the vision
     page 11 controls put back, the task form 6, the search page 1) and in Firefox with it
     off and on (13, 6, 1). In Chrome with the cache on #1924's reload already asks for the
     page and Chrome puts nothing back on a reload, so those cases pass there on either
     script.
  2. *Inside one session nothing changes.* Five cases serve `6e1a65de6`'s script and this
     change's to the same steps and compare, step by step, the controls the browser put
     back and what they hold, whether the page is hidden, and the page requests the server
     saw: A types, follows a link, goes Back, Forward, Back again, reloads, types again,
     reloads by a script, types again, follows two links and goes two entries back, at the
     vision page, the task form and the search page; Back to a page, a `replaceState`
     there as htmx makes one, then Forward to the page typed in; and a page typed in,
     another site in the same tab, this site again by its address, and Back twice to the
     page typed in (the review's second find). Equal at every step, in
     both engines, cache off and on (table below). The control that asks for every page
     built from history fails all twelve runs of the first three (the other controls are
     under Counts). Two runs are compared
     only when the browser answered each traversal the same way in both, from its
     back/forward cache or by building the page again: a driven browser now and then does
     not use its cache for a page, under either script (below), and a page restored and a
     page built again hold different things under any script. Such a pair is walked again,
     three times at most, and printed; a case whose third pair still differs that way
     fails.
  3. *Not for a moment.* With `DOMContentLoaded` held 1.5 seconds after the parser has
     finished, a recorder injected ahead of the page's own script reads every animation
     frame of every document of the tab from B's step Back on: 415 to 448 frames a run, in
     both engines with the cache off and on, none with a put-back value in a control that
     was on screen; the frames of the document built from history are all
     hidden. The control that takes the hiding out fails in Firefox, cache off and on (83
     to 91 frames showing a put-back value; Chrome puts the values back only once
     `DOMContentLoaded` has passed, so it has none to show there).
  4. *The three earlier walks pass whole on this tree*: #1923's 16 cases of 16, #1924's
     34 of 34 in each engine, #1925's 50 of 50 in Chrome and 47 of 47 in Firefox. One
     condition of #1924's walk was amended, in its case for the snapshot with the
     back/forward cache off: after a page is asked for again, the next Back in Firefox with
     the cache off is a new request that shows the next account, where it was htmx's
     `popstate` inside the same document; the rule's half of that case (the
     earlier account is never shown, and the third Back is the task list) is as it was.
- **Eight finds of the review, each fixed before the merge**: three in the first head
  (`2db7965a7`), two in the second (`14899771a`), two in the third (`0f9d2e9b4`), one in
  the fourth (`cd40dc761`). A ninth, of the fourth head, is filed and not fixed (item 7
  under found and not fixed).
  1. *A sign-in whose answer is no document.* The document that answers a sign-in passes a
     door as it loads. Where the answer is no document (a download, the Stop button, Back
     pressed before it comes), the next document the tab loads answers it; when that was
     the earlier account's page built from history, it passed the door, was remembered
     under the new mark and was left as the browser built it. Driven on that head: B sends
     the sign-in form and goes Back after the form is answered and before the page it sends
     on to has come, and B's page holds 11 of A's controls in Chrome and 13 in Firefox,
     cache off (with the cache on the restored page is reloaded, and neither engine showed
     a value). Now the check reads the mark the document found, before the door, and a
     page hidden there is not remembered: nothing put back, in all four.
  2. *A draft across another site.* Each write removed the items of entries the Navigation
     API did not list, and it lists only this origin's entries around the current one
     (seen: one entry listed on the page reached again). A learner who typed, went to
     another site in the same tab and came back by an address lost the item of the page
     typed in, and Back to it was asked for again: on that head 0 controls where
     `6e1a65de6`'s script has 11 (Chrome, cache off), and one request more in Firefox.
     Now no write removes another entry's item; a door passed in the tab removes them all.
     Firefox with its cache off puts nothing back across another site under any script.
  3. *The ask named the page by its path and query alone*, and a path that begins with two
     slashes, given alone, is read as another site's address (the 404 page loads the
     script at any path). The ask now names the origin. A unit case; no browser was driven
     to such a path.
  4. *An ask stopped twice.* The ask that followed a stopped one wrote a note any answer
     satisfied, so that no engine would be asked without end; after a second stop the old
     entry, loaded again, was taken for the answer and shown as the browser built it.
     Driven on the second head: B's reload after the second stop is shown with one request
     and no ask, holding 13 of A's controls in Firefox, cache off and on (Chrome puts
     nothing back on a reload). Now the note names the entry's id every time,
     and the old entry is asked for again however many asks were stopped. Nothing asks
     without end on its own: by the HTML Standard an entry that replaces another has a new
     id (seen in both engines), and each further ask follows a load a person made.
  5. *The unit pin read a route that takes only HEAD or OPTIONS as one that answers a
     POST* (no route is one). It now asks for an unsafe method; controls for each.
  6. *With no Navigation API, Back pressed again before the ask was answered.* The note
     there named no entry, and the next document the tab loaded was taken for the answer.
     Back pressed again before the answer came builds another entry from history, and
     that page took the note. Driven on the third head with the API taken away, the ask
     held by the server: the page the earlier account typed in is shown as the browser
     built it, 11 controls put back in Chrome and 13 in Firefox with the cache off (with
     it on, Chrome reloads the restored page and puts nothing back, and Firefox reads an
     older `sessionStorage` and asks again). Now the note counts the asks made in a row,
     and a page built from history is no answer to one: it is asked for again in its
     turn. The page after three unanswered asks in a row is shown, so that an engine that
     reported the answer itself as built from history would not be asked without end
     (Chrome 159 and Firefox 162 report it as `navigate` every time; Safari was not run).
  7. *A page put away hidden came back blank.* A page whose ask is not answered before
     the reader goes to another address can go into the back/forward cache hidden; shown
     again under the same mark it got no second `DOMContentLoaded` and no reload. Driven
     on the third head in Chrome with the cache on: Back shows the page hidden, from the
     cache. The `pageshow` handler now asks for such a page again. (Firefox built the
     page again in the same steps.)
  8. *The count a restored hidden page wrote.* Only where no entry is named: a page that
     loaded after two unanswered asks, was put away hidden and is shown again by the
     cache wrote the count it read as it loaded, plus one, though other documents had
     taken the note since; one more unanswered ask then reached the limit of three
     early. The ask at a restored page now starts a new row. A unit case, red on the
     fourth head. No browser was driven into that state: it needs one page kept by the
     cache and the next not. Before the push the changed line was read against the ask
     interrupted, repeated and made from a restored page, with the API and without (the
     new row only ever lowers the count, so it asks more and never shows more), and the
     cases that reach it were walked: the two no-Navigation-API cases, Back again
     before the answer, and the restored hidden page with the API and (a case added with
     this fix) without it, in both engines with the cache off and on, 20 of 20; with the
     branch taken out the restored page stays hidden in Chrome with the cache on, with
     the API and without.
- **Nothing is left hidden.** Where the ask finds no server: with the worker installed, the
  worker answers with the page it kept for the live session, B's own (both engines; where
  it kept none it answers the offline page: read in the worker, not driven); with no
  worker, the browser's own error page (Chrome's "This site can't be reached", Firefox's
  `about:neterror`); in each, once the server answers again, a reload is B's page with
  nothing put back. Where the ask is stopped before it is answered (the Stop button, driven
  as the driver's stop-loading), the page stays hidden and blank, and a reload of it asks
  again; that ask stopped too, the next reload asks again and is B's page with nothing put
  back; the control that takes the note's key alone
  for an answer fails there in all four runs. A page put away hidden, its ask unanswered,
  and shown again by the cache is asked for again (find 7; the control that takes that
  out leaves it blank in Chrome with the cache on). Where the tab's `sessionStorage` or `localStorage`
  is refused the page is shown as the browser built it (unit cases; no browser was driven
  with storage refused).
- **An engine with no Navigation API** (before Chrome 102, Firefox 147, Safari 26.2, by
  MDN's compatibility data) names no entry, so nothing can be remembered: there every page
  built from history while a mark is kept is asked for again. Driven by taking the API away
  from the page in both engines: the next account's steps put nothing back; inside one
  session a page the cache restores is left as it is (16 controls with what A typed, no
  request), and a page built from history is asked for again and comes back empty (one
  request more). Decided for the owner while the arc ran, on the ground that the rule is
  the security rule; it is one condition in the script (`isShownUnderTheLiveMark`). The
  note there counts the asks in a row (find 6 above): Back, and Back again before the
  ask is answered, driven in both engines with the cache off and on, ends on B's page
  with nothing put back.
- **Inside one session, before and after.** The walk's count at each step (the controls
  the browser put back, plus the controls holding A's text), the same under `6e1a65de6`'s
  script and this change's, control for control, with the same page requests. With the
  cache on each traversal was answered from it, under both scripts:

  | Page, engine, cache | Back | Back again | The driver's reload | A script's reload | Two entries back |
  |---|---|---|---|---|---|
  | Vision, Chrome, off | 14 | 14 | 0 | 0 | 14 |
  | Vision, Chrome, on | 24 | 24 | 0 | 0 | 24 |
  | Vision, Firefox, off | 18 | 18 | 0 | 18 | 16 |
  | Vision, Firefox, on | 24 | 24 | 0 | 18 | 22 |
  | Task form, Chrome, off | 9 | 9 | 0 | 0 | 9 |
  | Task form, Chrome, on | 12 | 12 | 0 | 0 | 12 |
  | Task form, Firefox, off | 10 | 10 | 0 | 10 | 10 |
  | Task form, Firefox, on | 12 | 12 | 0 | 10 | 12 |
  | Search, Chrome, off | 1 | 1 | 0 | 0 | 1 |
  | Search, Chrome, on | 5 | 5 | 0 | 0 | 2 |
  | Search, Firefox, off | 1 | 1 | 0 | 1 | 0 |
  | Search, Firefox, on | 5 | 5 | 0 | 1 | 1 |

  Forward to the page typed in, after Back and a `replaceState`: 11 controls put back in
  Chrome and 13 in Firefox with the cache off, 16 from Chrome's cache with it on, under both
  scripts, and no request. (In Firefox with the cache on the page was given an `unload`
  listener so that its cache would not keep it; Firefox then put nothing back, under both
  scripts.) Back twice to the page typed in, across another site: 11 controls put back in
  Chrome with the cache off, 16 from the cache in both engines with it on, none in Firefox
  with it off, under both scripts, and no request.

  One step inside a session does change, by one request and nothing on screen: Back to the
  sign-in page from the session that began on it, where the browser builds the page again.
  The server sends a signed-in reader on, the page it sends them to is built for an entry
  last shown before the sign-in, and it is asked for again (the next account's first Back
  in the walk: 2 page requests in Chrome with the cache off and on and in Firefox with it
  off, 1 on `6e1a65de6`'s script; Firefox with the cache on shows the sign-in page from its cache, no request, on
  either script).
- **What a browser's own storage does, measured.** Firefox 162 shows a page its
  back/forward cache restores the `sessionStorage` it had when it was put away, and a
  reload of that page reads the same old copy; Chrome 159 shows it the tab's current one.
  So the tab's memory is one item an entry, each written only by a page shown for that
  entry, and no page writes back what another page remembered. A reload keeps the entry's
  key and id, and `location.replace` keeps the key and changes the id (both engines). Chrome
  holds a script's `Runtime.evaluate` while a navigation the page started is pending, so
  the walk reads the stopped ask from the server's arrival log. A driven browser does not
  always use its back/forward cache: in the 18 same-session pairs walked with the cache on
  before the walk waited for its own recorder, the cache did not hold a page in 2 runs
  under `6e1a65de6`'s script and in 4 under this change's (5 in Chrome, 1 in Firefox), and
  in 1 of 4 runs of this change's script with its `sessionStorage` write taken out;
  Chrome's word to the driver, the one time it was read, was `IgnoreEventAndEvict`, under
  `6e1a65de6`'s script. With the walk waiting for the worker and for its recorder before a
  page is left, none in the whole walks run since, and no pair was set aside. Read as the
  driver's timing and not as this change's doing; not proved.
- **What it does not reach.**
  1. *A closed tab the next account reopens in Firefox.* Firefox's session store keeps a
     closed tab's form values and writes them into the page after it has loaded, by its own
     path. Measured in Firefox 162 on `6e1a65de6` and on this change's script: A closes the
     tab on the page typed in, B signs in in another tab and reopens the closed one by the
     browser's own reopen, and 11 values A typed are in B's page, written after the page
     was asked for again (two requests). Only `autocomplete="off"` on each control keeps a value out of that store (read
     in the source, `SessionStoreUtils.cpp`; measured), and it also ends a learner's own
     Back; no control carries one. A tab closed on a later page put nothing back. Chrome's
     reopened tab was not driven.
  2. *A session restored when the browser starts again*: not driven in either engine.
  3. *The ask stopped by hand* leaves a blank page until it is reloaded; each reload asks
     again, however many asks were stopped. On an engine with no Navigation API no entry
     is named: a page built from history that follows three asks in a row, none answered
     (Back pressed again before each answer, or each ask stopped and the page reloaded),
     is shown as the browser built it.
  4. *A tab left open* across the next account's sign-in still shows what the earlier
     account typed in it, as it shows the rest of that page (#1924's section); reloaded, it
     is the next account's page with nothing put back.
  5. *What an account typed and sent*: see found and not fixed, 1 and 3.
- **Browsers.** Run: headless Chrome 159.0.8154.112 and headless Firefox 162.0.2 on Linux,
  on `http://localhost`, each with the back/forward cache on and off, and each with the
  Navigation API taken away from the page. Not run: Safari (WebKit) on any device, so
  Safari is unverified; any phone; https; a person's own reload key in Firefox (the
  driver's reload and a script's were); an installed PWA window. By hand on an iPhone
  (Safari, then the installed app), with two accounts:
  1. Sign in as the first account. Open Life Path, Vision, and type a sentence into the
     box; do not send it. Open Tasks, New Task, and type a title; do not send it. Follow a
     link to another page.
  2. Go Back twice, then Forward twice: each form shows what was typed.
  3. Sign out by the navbar link. On the page the sign-out lands on, sign in as the second
     account.
  4. Go Back until both forms have been passed: each is the second account's own page, its
     fields empty, and the first account's text is never seen, not even as a flash. Reload
     each: still empty.
  5. On an iPhone older than iOS 26.2 step 2 is expected to show the forms empty where
     Safari builds the page again; say which it did.
- **What it costs.** For the next account, one more request for each earlier page it goes
  Back to. A learner who signs out and in again is not given back what they typed before
  the sign-out. One more request at the sign-in page's entry (above). On an engine with no
  Navigation API a learner's own typed text is not put back into a page built again.
- **Counts.** This change's walk, one command: the 21 cases it had before the last fix,
  in each engine with the cache off and on, 84 passing, walked whole on the head before
  that fix (`cd40dc761`); on the last head the five cases that reach the fix's line, 20
  passing (the 22nd case is one of them). The 21-case walk on `6e1a65de6`'s script fails in
  each of the four (Chrome, cache off: 15 of 21 fail; Firefox, off: 14; Firefox, on: 13;
  Chrome, on: 3, the stopped ask and the two cases that wait on an ask that script never
  makes; over three earlier whole runs Chrome with the cache on failed none, one or two
  more, each a case in which it did not keep the page in its cache that time and built
  it from history; the five same-session cases pass in all four, as they must). The
  controls, each a change to this script served to the walk: every page built
  from history asked for again, 12 of 12 same-session runs fail; no hiding, the frames
  case fails in Firefox, cache off and on; the note's key alone taken for an answer, the
  stopped ask fails in all four; a write that removes every other entry's item, or the
  entries the Navigation API does not list, the two cases that read the tab's memory fail
  (4 of 4, and 2 of 2 with the cache off); a document that answers a sign-in never asked
  for, that case fails with the cache off in both engines (with it on, Chrome reloads
  the restored page and puts nothing back, unless it did not keep the page, and in
  Firefox the reloaded page reads an old `sessionStorage` without the sign-in's note);
  with no Navigation API, the next document taken for the answer, Back again before the
  answer fails with the cache off in both engines; no ask at a restored hidden page, that
  case fails in Chrome with the cache on. vitest 306
  passed in 25 files (the script's file 87; on `6e1a65de6`'s script 39 of the 87 fail);
  each of the 62 changes made in turn to the new lines of the script fails at least one.
  Unit tier 21308 passed, 2 xfailed. The integration file of #1925, alone at the CORE
  tier, 144 passed; the integration tier was not run whole on the laptop (CI runs it).
- **Three fixes in the tests of #1925**, owed from its review (its item 7), with no source
  change. The integration file's fixture replaces the vision service's LLM service and the
  report generator's chat port with nothing for its span and restores them after; with a
  stand-in that records and raises put where the FULL tier composes a client, the file
  passes with nothing recorded, and fails once the replacement is taken out (7 cases, the
  stand-in reached). The unit pin reads every route that takes an unsafe method and does
  not take GET: of the 851 routes read, 307 do not take GET and none of those takes HEAD
  or OPTIONS; one control registers a POST beside HEAD and beside OPTIONS (both read),
  another a route of HEAD or OPTIONS alone (not read), and each fails on an earlier
  condition. The two comparisons read `EntityType.PRINCIPLE.plural_slug()`.
- **Found and not fixed.**
  1. *The browser's own form history offers what an account typed and sent.* Read in
     Firefox's form-history store after the walk: the sign-in `username` and a sent task
     `title`; the search words were not there. It is offered under the field to whoever
     types next in that browser. `autocomplete` on single fields is the only lever. Chrome's
     store was not read.
  2. *The sign-in page after a sign-out holds the earlier account's sign-in name in Chrome*
     (put back by the browser into the page built again); no password, in either engine.
  3. *The next account's Back to the search page carries the earlier account's words in the
     address* (`/search?query=…`), and the page searches them as the next account. The
     words were sent, and are in the tab's history as an address.
  4. *Firefox restores the sign-in page from its cache with the next account's own name and
     password in it*, right after that account signs in and goes Back. It is their own, on
     a page of no session, which is left as the browser shows it.
  5. *A hidden input is put back by Firefox* as any control is (the task form's goal picker
     above). A password and a file were never put back into a page built again.
  6. *`hx-preserve` is used once* (`ui/activities/choices_views.py`) and Alpine's `$persist`
     nowhere (grep): neither keeps a typed value across a page load.
  7. *What an account typed into a password recovery page and did not send* (the review's
     ninth find). A page of no session (one that holds a sign-in form, `/forgot-password`,
     `/reset-password`) is left as the browser builds it, as #1924 leaves one the cache
     restores. Measured on `6e1a65de6`'s script and on this change's, the same in both: an
     email address typed into `/forgot-password` while signed in and not sent is in the
     next account's page after Back, in both engines with the cache off and on. A reset
     token typed into `/reset-password` by a visitor who is not signed in was not shown:
     the server sends a signed-in reader on from that address, in all four runs under
     both scripts (a page the cache restored there would be left as it is; none was in
     these runs). Ruled 2026-12-27: filed for a later decision together with the other
     sign-in-form items (2 and 4 above); nothing built here.
  8. *The tab keeps one item for each entry it showed until a door is passed in it or it
     is closed.* Where the tab's store is full an entry is not remembered, and is asked
     for again when built again (a learner's own typed text is then not put back there).
     Not measured at that size.
  9. *In Firefox, Forward after a cancelled ask led elsewhere.* The next account goes Back
     two entries to a page whose ask the server holds, presses Back again before the
     answer, then Forward: Firefox 162 showed the sign-in page's entry, not the page whose
     ask was cancelled (cache off and on; Chrome showed that page). Nothing of the
     earlier account was shown. Seen once in each cache setting, not looked into.

**Lesson:** what a browser keeps for a page it keeps in more than one place, each with its
own life: the document (the back/forward cache), the history entry (form values), the tab
(`sessionStorage`, of which Firefox hands a restored page an old copy), the browser (a
closed tab, form history). A remedy is measured against each of them by name, and a walk
that reads its own evidence from one of them is checked for the same staleness first.
And a path added to answer a finding is new code: each of four review rounds found its
hole in the lines the round before had added (the note, its retry, its count where no
entry is named, that count at a restored page). Such a path gets its own pass before the
push: the ask interrupted, repeated, and made from a page the cache restores.

## One life path under designations at once, measured (2026-12-28, #1931)

`main` was at `750c9c825`. Row 8 recorded this as found and not fixed (its item 1), and the
owner ruled the fix on 2026-12-25: "a small PR of its own, the focus move's shape". The rule: a
learner has one life path, whatever two requests at once do; a designation that another
replaces is one that happened earlier, not an error.
No page, context field, relationship type, constraint or stored type changes.

- **The defect, through the real method.** `LifePathBackend.designate_life_path` of
  `750c9c825`, 40 rounds a pairing, for a user with no other edge and for one with 120, on the
  bare driver and on the app's (which sends a statement again when the server ends it for a
  deadlock). The two figures in a cell are the two users.

  | At once | Bare driver: rounds that end with more than one edge | statements ended for a deadlock | App's driver: rounds that end with more than one edge | sent again |
  |---|---|---|---|---|
  | two paths, none held | 40, 39 | 0, 0 | 37, 39 | 0, 0 |
  | two paths, a third held | 11, 22 | 28, 15 | 21, 26 | 13, 6 |
  | two paths, one of them held | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
  | one path twice, none held | 0, 0 | 0, 0 | 0, 0 | 0, 0 |
  | one path twice, another held | 0, 0 | 21, 10 | 0, 0 | 9, 1 |
  | three paths, one of them twice, none held | 37, 39 | 3, 1 | 35, 35 | 4, 4 |

  Nothing removes the second edge until the next designation. Each reader takes whichever
  edge its read meets first, so the alignment page's two reads can name two paths. With one
  of the two paths already held no round ended with two edges, and the test met the other
  half of the fault there: the designation of the held path answered with no date, its edge
  deleted by the other statement before the answer was read. At the two doors, the
  recommendation card's form and the JSON API at once, the first round ended with two edges
  and both requests answered 200. The live graph, counted read-only by the orchestrator the
  same day: 3 users, none with an `ULTIMATE_PATH` edge.
- **Who writes the edge.** Each statement in `adapters/` and `scripts/` that merges, deletes or
  sets a property on it, by shape:
  1. *Named:* `designate_life_path` (merge, delete), `remove_designation` (delete; staged, no
     door), `update_alignment_score` (the scores on it). `record_alignment_snapshot` finds the
     path by it and merges an `ALIGNMENT_SNAPSHOT` edge. The migration of 2026-10 rewrites its
     stamps on a graph it has not yet run on.
  2. *Handed a type:* each was handed `ULTIMATE_PATH` on a test graph, between a user and a
     path, both ways. `create_relationship_with_properties` and
     `Neo4jQueryExecutor.create_relationships_batch` wrote it; neither has a caller that hands
     it. The universal backend's `create_relationship` and batch refused it (no relationship
     config names the type); an edge file, the statement behind the link doors and a file's
     link fields bind no user and wrote nothing. `UserBackend._merge_user_edge` would write it:
     it is private and each of its callers names a literal type.
  3. *Deletes and property setters handed a type* (`delete_relationship` and its batch,
     `update_relationship_properties`, `increment_traversal_count`) act on it when handed it.
     None can leave a second edge.
- **Who assumes at most one.** `get_designation`, `get_user_life_path`,
  `get_alignment_snapshots`, the two context statements (`LEARNER_STATE_QUERY`,
  `LIFE_PATH_KNOWLEDGE_QUERY`) and what reads through them. `link_to_designated_life_path`
  matches the path it is given, so with two edges it admits either.
- **The statement.** One auto-commit statement, `move_focus`'s shape: match the user, take the
  user node's write lock (`LOCK_LEARNER`), match the path, delete the user's edges to every
  other path, merge this one, answer. The profiled plan reads nothing of the edge or the
  path before the lock. It rests on Neo4j's own documentation. Operations manual, *Concurrent
  data access*: "When adding, changing, or removing a property on a node or relationship, a
  write lock is taken on the specific node or relationship", and "The locks are added to the
  transaction and released when the transaction finishes". Cypher manual, *MERGE*: "Cypher has
  no constraint that limits the number of relationships of a given type between two nodes, so
  the guarantee is provided by the locking behavior used by `MERGE`", a guarantee about one
  pair of nodes, and two paths are two pairs. The manual does not say that setting a property
  to the value it holds takes the lock; the test that holds one designation's transaction open
  measures it.
- **The rules, each with its test**
  (`tests/integration/test_one_life_path_at_once.py`, on the driver that sends nothing again;
  `tests/integration/routes/test_life_path_designation_doors.py`, through both doors).
  1. *One edge, to a path asked for, and no refusal:* seven pairings, 25 rounds each; the card
     and the API at once, 12 rounds, both 200, nothing sent again. *The control:* the second
     designation is made to wait for the first's open transaction. The statement ends with one
     edge; the same text less its lock ends with two, every time.
  2. *Designating the current path keeps its date:* alone, and twice at once.
  3. *The answer is what the write left:* the edge that stands is one of the answers, date
     included. The service had filled a missing date with the moment of the request; it now
     answers the row.
  4. *Two edges become one at the next designation:* two edges seeded by hand; a third path
     designated leaves that one, one of the two leaves it with the date it had. Every edge to
     another path goes, however many. (Two edges to one path would stay two: `MERGE` matches
     both. No writer makes them.)
- **After.** The same pairings, 60 rounds each, twice: 2,880 rounds, one edge at the end of
  each, no deadlock on the bare driver and nothing sent again on the app's.
- **Beside the other writers** of the user, the path or the edge: seventeen, 40 or 60 rounds
  each on each driver, before and after. After, no pair ends in an error on the app's driver
  but the last below, and one edge is left beside each write that does not itself remove it.
  - *Gone, for the writers that take the user first too:* on the bare driver a sign-in ended
    the designation 24 rounds of 60 and was ended by it 18, a focus move and a Ku mastered were
    ended 9 and 8 of 40; none is ended now.
  - *Made and closed here:* two writes merge an edge between the same two nodes the designation
    locks. With the designation taking the user first, the day's snapshot, which follows each
    designation, was ended 16 rounds of 40 (0 before), and an enrolment in the path 16 (1
    before; the review's find). Both take the user's lock first now: 0 of 60, and nothing sent
    again. The enrolment beside its other neighbours: a focus move, a Ku mastered, the snapshot
    and a sign-in ended it 8, 4, 5 of 40 and 37 of 60, and none does now.
  - *What the lock costs:* a write that creates an edge of the user without taking the lock (a
    goal created, an interest expressed) holds the user shared and then waits for more. Beside
    the designation, one of the two is ended 20 and 25 rounds of 60 on the bare driver (8 and 2
    before); beside the snapshot 8 and 11 (0), beside the enrolment 9 and 18 (0). On the app's
    driver an auto-commit statement is sent again, 6 to 17 times in 60 rounds, and answers. A
    statement inside an explicit transaction is never sent again, and the vault sync's node batch,
    which merges the owner's `OWNS` edge, is one: beside a designation a one-file batch was ended
    10 times of 1,400 on `750c9c825` and 12 of 1,400 after, beside the enrolment and the day's
    snapshot never. Its files are taken by the next sync. What the creates above meet is the lock's
    own cost, the same for each learner-state write that takes it.
  - *As before:* a path deleted while a designation waits to merge to it (the vault sync's
    deletion) ends the designation with `EntityNotFound`, 18 and 18 rounds of 40, 19 and 20
    before.
- **The cached context.** Row 8 read that nothing drops it; measured: with the context cached,
  the next read after a designation held the older path, for up to five minutes.
  `designate_and_calculate` drops it after the designation (which stands when the score is
  refused) and after the score (a context built between the two has the path and no score). The
  alignment itself was never computed from the cache: it reads the designation from the graph.
- **The date** was a naive string of the UTC clock and is now `now_utc()`'s, with its offset:
  still a string, read by the same parser. The migration's rule for it reads both forms.
- **The score** was stored on whichever path the user held when it was written, so one
  calculated for a replaced path was stored on its successor (measured at the door: 0.075,
  computed for the first path, on the second). `update_alignment_score` and
  `record_alignment_snapshot` now name the path the score was computed for, and write nothing
  when it is no longer the user's.
- **The two generic writers refuse the type** through
  `RelationshipName.is_one_per_user_and_kind`, which now answers for `ULTIMATE_PATH` as for
  `FOCUSES_ON`: no registry entry and no new refusal, a test per writer. No test or seed wrote
  the edge through either.
- **Counts.** The new files: 22 and 7 tests; on `750c9c825`'s source 13 and 6 fail (which of the
  race cases do differs by a run). 19 mutations of the statement, the two score writes, the
  enrolment, the service and the predicate: 17 fail a test. Four of those first survived for a
  case the tests lacked and were given (a step designated as a path; the snapshot, which an edge
  left by an earlier round kept from merging; the context built between the two writes; the
  score of the path that replaced the one asked for), and a fifth was a mutation that changed
  nothing and was rewritten. Two are equivalent: without `DISTINCT` the answer is the first of
  equal rows, and without the guard on a missing path the score's statement matches nothing.
- **Found and not fixed.**
  1. *The writes that create a user's edge without the user's lock* (each entity's creation,
     through its `OWNS` edge, and `UserBackend._merge_user_edge`): the figures above. The remedy
     is the same line in each, and each create would then wait for the user's other writes.
  2. *A designation whose path is deleted under it is answered as a database error, not as not
     found*: the figures above. `UserBackend._focus_state` reads that server code as nothing
     there.
  3. *`remove_designation` takes no lock either* (staged, no door): ended 2 times of 40 beside
     a designation before, 3 after, on the bare driver.
  4. *The answer can speak of two paths.* A request overtaken between its designation and its
     calculation answers its own designation and the alignment of the path that replaced it,
     each under its own uid. Each is true of the moment it was read.
  5. *The vision's date is still a naive string* (`LifePathCoreService.save_vision`), as is
     `calculated_at` in the alignment's answer: the UTC arc's writers.
  6. *A context build already running when the cache is dropped is cached after it*, so the
     window of row 8's item 9 is a designation's too (raised again in this review). It is every
     write's, and its remedy is the cache's.

**Lesson:** a lock added to one statement is a new order for each statement that touches the
same nodes, and the first to meet it is the one that follows it in the same request. The
snapshot had never deadlocked with a designation; it did in 16 rounds of 40 once the designation
took the user first. The enrolment was the second, measured and at first left as a find: a
deadlock the change makes is the change's to close. The mix is measured again after the fix,
beside each other writer, and a round starts from a graph in which each of them still has
something to write: the test of this pair first passed without the snapshot's lock because the
round before had left the snapshot's edge in place.

## What a choice file can say, measured (2026-12-28, #1932)

`main` was at `c94f352d9`. #1920 left two things a choice's file could not do: say that the choice
went against a principle, and keep from undoing a mark made in the app. #1921 left a file's
`reviews:` refused. The owner ruled on 2026-12-25 that the file gets a key for the mark and that the
reviews are designed with it, and on 2026-12-28 what an old line does and that the reviews stay in
the app for now. No page, context field, relationship type, constraint or stored property changes.

- **Measured on `main`.** `connections.went_against` was refused as no field of a choice. A file
  named a principle as informing, the page marked the choice against it, and the file was read again:
  an unchanged file is not read, so the mark stood; the body edited, `--force`, a rename, the
  single-file door, and the principle's own file (`connections.informs_choice`) edited each put the
  informing link back and the mark was gone. With the key and without the second rule, the same
  held the other way: a file's `went_against` line undid a move to "Informed by".
- **The key** is `connections.went_against`, one `yaml_field_path` on the choice's
  `principles_gone_against` in the registry, so the field's guard, its link, its retraction, the
  refusal of an unknown field and the preview are the ones each link field has. The principle's
  file has no key for the mark: the choice is what went against it.
- **What a choice's file can say, as built.**

  | The file | What its ingest does | Test |
  |---|---|---|
  | names a principle under `went_against` | the mark, on the owner's principle and no one else's (another user's, or one that is not there, is a warning and no link) | `test_personal_vault_doors.py`, three doors |
  | moves it from one key to the other | the link moves | `test_choice_against_principle_doors.py` |
  | names two principles, one under each key | two links | same |
  | names one under both keys | refused whole, naming the principle; the choice stored before is as it was; the preview lists it | `test_personal_vault_doors.py`, three doors and the preview |
  | takes the line out | the link its line wrote goes | `test_choice_against_principle_doors.py` |
  | still holds a line the app has moved since | nothing: the app's move stands, both ways, and still stands when the line is taken out | `test_personal_vault_doors.py`: edited through each of three doors, forced, renamed, renamed and edited; the principle's own file through three doors |
  | is renamed and rewritten in one sync, still holding it | the same: the row of the file it was is asked | `test_choice_against_principle_doors.py` |
  | gains the line since, or takes it out and later puts it back | the line is written, the move goes | `test_personal_vault_doors.py`, three doors, both ways |
  | holds a line whose link was removed in the app | the line writes it again at the file's next ingest | same |
  | names `reviews:` | refused whole, as before | #1921's |

- **How an old line is told from a new one.** The tracker row's `authored_edges` fingerprint, which
  retraction already reads, holds the lines of the file's last ingest. `already_named_targets` picks
  the ones whose link takes another's place, both doors hand them to the link statement, and the
  statement passes over such a target while the pair holds the other link. One condition; nothing
  new is stored. The single-file door reads the row before it writes instead of after.
  The condition asks whether the *other* link is there, not whether its own is missing: a link
  removed in the app comes back, as each link written in a file does.
- **When the last lines cannot be read,** each line counts as old. The directory door leaves the
  file pending, so the next sync writes what is new in it; the single-file door stops before it
  writes anything. Both report it. *Test:* one principle moved in the app and one newly named, with
  the read failing once: neither move is undone, and the next sync writes the new line alone.
- **A move back in the app while the file is being read** (found in review). A line moved to the
  other key took the old link out twice: in the statement that wrote the new one, and again in the
  retraction that follows. A move back made between the two left the pair with no link. The
  retraction now leaves out what the statement replaced. *Test:* the page's write put between the
  two, three doors, both ways.
- **Two files that share a link behave as on `main`,** and that is not one rule. Four link types can
  be declared from both ends, and each file is diffed alone. A line moved from one file to the other
  in one sync, each way and each file saved last, after a property was set on the link by hand,
  measured alike on `main` and here:

  | The pair | After the sync |
  |---|---|
  | a goal and a habit (`essentiality`, set through the app) | no link in 2 of 4, the default tier in 2 |
  | a goal and a principle (`weight`) | no link in 2 of 4, the default in 2 |
  | a goal and its sub-goal (`progress_weight`) | no link in 4 of 4 |
  | a choice and a principle | no link in 2 of 4 |
  | a path and a step (`sequence`) | no link in 2 of 4; the list position or none in 2 |

  The link is lost when the file that received the line is the one saved last (between two goals,
  each time): its link is written, and then the other file's is retracted. The receiving file's next
  read writes it again. Two ways of
  keeping it were built, and review found a fault in each. Leaving an edge that another file of the
  sync declares kept, among others, a link nobody names when that file's own write failed. Making
  each retraction first, for every file of every type, took a file's old link away when the write of
  its new one failed: an exercise whose `teacher:` changed had none until a later sync succeeded.
  Mike had agreed beforehand that the handling comes out if the second failed too. *Test* of what
  that one broke: `test_a_changed_target_whose_write_failed_keeps_its_old_edge`.
- **Two cases come with the new key,** since a choice's file and a principle's can now disagree. Both
  measured.
  1. *Both new to one sync:* the one whose type's links are written last decides. The files are read
     newest first and each type's links are written in the order its first file was met, so of two
     files it is the one saved first, and a third file of either type can change it.
  2. *The choice's file drops its line while the principle's still says it informs:* the pair is left
     with no link when the principle's file is not read in that sync, or is the one saved last; its
     next read writes the informing link.
- **At once.** The file still holds its informing line while the page marks the choice. The
  link statement beside the page's door, its start moved through the door's request, 100 rounds
  each, twice:

  | The statement | The pair at the start | Rounds that ended with the mark gone | Rounds the two overlapped | Rounds the server showed one waiting for the other |
  |---|---|---|---|---|
  | `main`'s | informed | 113 of 200 | 150 | 42 |
  | `main`'s | no link | 127 of 200 | 121 | 29 |
  | this one | informed | 0 of 200 | 107 | 31 |
  | this one | no link | 0 of 200 | 108 | 29 |
  | this one without its lock | informed | 0 of 200 | 96 | 6 |
  | this one without its lock | no link | 16 of 200 | 100 | 24 |

  The server's waits were polled, so they are a floor. A whole sync of the edited file beside the
  page, 60 rounds: the mark stood in each, no sync reported anything, and a wait was seen in 5.
  *Tests:* the statement beside the page, 25 rounds for each of the two files; and the mark's
  transaction held open while the file's statement starts, with the unlocked statement as its
  control, which undoes the mark every time.
- **A link statement the server ends.** A sync's link batch is an explicit transaction, and nothing
  sends one again. Each writer of the two links takes its locks in uid order, so the ring was made
  by hand: a second writer holding a principle and asking for the choice, 16 times. The server ended the
  one holding fewer locks: the other writer 8 times, and the sync the 8 times that writer held 200
  more. The sync then reported the batch and the server's reason, the pair was as the app had left
  it, the file stayed pending, and the next sync wrote its new lines, 8 of 8: the row still says
  which lines are new. *Test:* the statement failing once, three doors.
- **The reviews stay in the app** (ruled 2026-12-28). A file that names `reviews:` is refused as
  before. The design, what was measured for it and its one open question are in
  [its case file](../choice-reviews-from-a-file.md).
- **Counts.** On `main`'s source 40 of `test_personal_vault_doors.py`'s 120 tests fail and 10 of
  `test_choice_against_principle_doors.py`'s 63, and two unit files do not load. The three tests
  added to `test_frontmatter_edge_retraction.py` pass there too: they hold what `main` does when a
  link write, a retraction or the read of the last lines fails. 28 mutations of the source as it
  stands, each caught; one first survived (a key's value read letter by letter) and was given a case.
- **What it costs the learner.** An old line stays in the note, out of date, until they edit it, and
  no sync says so. A line they only leave in place after pressing Remove in the app puts the link
  back. Mike was told both.
- **Found and not fixed.**
  1. *An unquoted date inside `metadata:` in one file stops the whole sync.* YAML reads
     `metadata: {seen: 2026-12-01}` as a date, `json.dumps` in the node write raises `TypeError`,
     and the reconciler's sync ends with nothing stored, the healthy file beside it included; the
     single-file door answers a system error; the date in quotes is stored. Measured on `main`.
     (Fixed in #1933: [§ measured](#a-value-inside-a-map-in-a-vault-note-measured-2026-12-28-1933).)
  2. *Where the last lines are not on record the file still wins*: a row with no fingerprint, a lost
     row whose file is then edited, a sync that wrote the link and failed to stamp the row. Each
     reads the line as new.
  3. *A line moved back before a failed sync is retried is taken for an old one.* A choice's file
     moves a principle to the other key, the link is written, and the row is not: the delete of
     another line the file dropped failed, or the stamp itself did, and of a failed stamp the sync
     says nothing. The author moves the line back before the next sync. The row still holds it from
     before, so it is passed over as old, the row is stamped, and the pair keeps the link the author
     took back; a forced sync does not change it. Measured, three doors. It needs a server's failure
     and an undo before the next sync, and `main` cannot reach it (the key is refused there). The
     way out: move it on the choice's page, or take the line out, sync, and put it back. An idea,
     not built: record the file's current lines and the deletes still owed when a delete fails. A
     failed stamp has nowhere to record it. There is a third way in: the link pass commits a batch
     of 500 files at a time, and when a later batch fails after an earlier one was committed, the
     earlier files' lines are not recorded either.
  4. *Both files hold an old line, the app has removed the link, and one sync reads both*: the first
     of the two written stands, and the other is passed over. That is the file saved last.
  5. *An Edge file writes its link each time it is read*, over a later move. It is the content
     vault's, and its one link is all it says.
  6. *An edge two files declare* goes when one of them drops its line and the other is not read in
     that sync, though the other still names it. Read at source, as on `main`; the row of each
     file knows what it declared. The same end is reached when a line moves and the file that
     *gave it up* fails, in its retraction or in its link pass: the link is there after that sync,
     which reports the failure, and the next sync retracts it while the receiving file, already
     stamped, is not read. Measured on `main`: 8 of 8. And when the choice's file drops its mark, the
     principle's newly says it informs, and the learner marks the choice again in the app between
     the two writes of that sync, the pair is left with no link until the principle's file is next
     read. Measured.
  7. *A principle nobody owns* is admitted by the file's guard as unowned published content and
     refused by the page's door. No door makes one.
  8. *A line naming a principle that is not there yet counts as new at the file's next edit.* The
     target is dropped before the fingerprint is recorded, so once the principle exists and the app
     has linked the pair the other way, any edit of the file undoes the app's link. Measured through
     the directory sync and the reconciler, where it was the same before #1932; the single-file door
     had already written the line. An idea, not built: record what the file declared apart from what
     was linked.

**Lesson:** a race test has to be seen failing on the statement it is about. The one written for the
old line passed on `main`: both writes were started together, the page's is the slower, and so the
mark always landed last. With the file's start moved through the door's request it fails there
by the ninth round. The held-open case beside it says which order it measures, and does not hang on timing.
A second: an order changed for one pair of files is changed for each file of each type, so the cases
to ask of it are the ones with a single file and a write that fails.

## A value inside a map in a vault note, measured (2026-12-28, #1933)

`main` was at `e7b39b6f4`. #1932 found that an unquoted date inside `metadata:` in one file ends the
whole sync (its item 1). No page, context field, relationship type, constraint or YAML rule changes,
and what was stored before is stored with the same bytes.

- **Measured on `main`.** YAML makes a date of `2026-12-01`. At the top level of a note the mapper
  stores it as text; inside a map, or a list of maps, it went to `json.dumps`, which raised, and the
  sync ended there. It is not only `metadata:`. A goal's milestone declares its `target_date` a
  date, and a goal file whose milestone has one, unquoted, ended the sync; so did a goal's
  `progress_history`, a principle's `alignment_history`, an exercise's `form_schema` and a goal
  template's milestone. A set, binary, a map that holds itself and a whole number of more than
  4,300 digits ended it too.
- **What an ended sync left,** a vault of seven notes, one of them the goal, synced twice:

  | | On `main` | Now |
  |---|---|---|
  | Notes stored | those whose type was written before the goals: five of six, or one, by which file was saved last | seven |
  | Notes recorded as synced | none of the seven, so each is read again | seven |
  | A note deleted since the last sync | still in the graph | gone |
  | A knowledge note, after the second sync | two copies: its uid is kept in the row that was not written | one |

- **The rule.** Both writers, for a model and for a patch, hand a map, a list holding one and a
  nested dataclass to one function, `_json_text`. A date or an instant anywhere inside, a map's keys
  included, is stored as its ISO text. A kind JSON has no form for refuses the write as a value its
  field cannot read does, and the vault door refuses that one file: `'metadata' holds {'x'}, which
  that field cannot read (set data has no place in it: write text, a number, a date, a list or a
  map) — fix or remove the line`. What such a map can hold is a closed list: PyYAML's safe loader
  builds twelve kinds, and each was tried.
- **Why a walk of our own.** `json.dumps` asks its `default` hook about a value it cannot write and
  never about a key. Pydantic's `to_jsonable_python` would answer for both, and would store a set as
  a list, binary as text and an empty key as `"None"`. A map that holds itself is met again within
  itself and refused there. The first form walked it until Python's stack ended, copying what lay
  beside the loop at each level (found in review): a list of 20,000 small maps beside one took 36
  seconds and 3.8 GB, and takes 0.04 seconds and 3 MB now.
- **What each thing in a map does now.** *Tests:*
  `tests/unit/adapters/test_dates_inside_a_stored_map.py`, and one through three doors,
  `test_personal_vault_doors.py`: a goal, a choice, a refused choice and a plain one in one sync.

  | In the map | Result |
  |---|---|
  | a date, quoted or not | stored as `2026-12-01`; a milestone's is read back as a date |
  | an unquoted instant | stored in ISO form, `2026-12-01T09:30:00` |
  | either as a key | its text; beside the same key in quotes, the later line stands |
  | a set, binary (a key too), a map holding itself, a number too long | its one file refused |
  | a value nested past about a thousand levels | its one file refused, by this rule instead of the one for what no answer can send |

- **The doors.** 38 notes, each beside a healthy one, through the reconciler, the directory sync, the
  single file, the preview and the dry run. The six activity types, a life path, a Ku, a path step, an
  exercise, a template and a map of content follow the table. A `user_entry` note and a Group file never
  ended a sync: each was reported as one failed file, and a date in either is now stored. An Edge
  file's properties do not pass through the mapper: a date in `observed_at` is stored as a date, a
  map in `evidence` is one failed file, as before. The preview lists none of these refusals, as it
  lists none the write makes.
- **The app's own doors hand no writer a map holding a date.** Each map handed to a writer was
  recorded over the unit suite and thirteen integration files: 705, and the 20 that held a date
  were this change's own tests.
- **The same bytes.** 7,200 generated maps over each field of each stored class that could take one,
  through both writers, `main`'s source and this one: 16,010 answers were stored on `main`, and each
  is the same text here. With a key written another way the comparison reports 8,172.
- **A list item is named by its place.** A milestone or an option without its `uid` was already
  refused at the sync, as `Milestone None`; the report now says `in item 2`. It says nothing else the
  item holds: the same words are the log line of a stored item no read can read, and a review's note
  goes into no log line (found in review, where the report first showed the item). Two documents
  said such an item was stored and came back as text; they say what happens, and
  [its case file](structured-list-items-need-a-nested-uid.md) is closed.
- **Counts.** On `main`'s source 28 of the new file's 32 tests fail and the integration test fails
  through each of its three doors. 35 mutations, each caught; one first survived for a case the tests
  lacked (a deep value no message can print) and was given it. The cost of the walk: 4 µs for a daily
  note's metadata, 0.06 ms for ten milestones, 4 ms for a map of 72 KB.
- **Found and not fixed.**
  1. *Three top-level values still end the sync:* a whole number past 64 bits
     (`duration_minutes: 12345678901234567890`), a lone surrogate (`title: "T\uDC80"`), and a number
     of more than 4,300 digits. The driver refuses the first two, and no message can print the third.
     An Edge file whose `evidence` is a set, or a map holding itself, ends it too. **Done
     2026-12-29 (#1935):** each refuses its one file.
  2. *A sync ended by an exception makes another copy of each knowledge note it reads,* at each
     try: the table above. It needs one of the values in item 1 now, or any other exception.
  3. *A `user_entry` note with a date as a key in `metadata`* is one failed file: the request's model
     asks for text keys, and the report is that model's own words.
  4. *A `user_entry` note stores `metadata: {a: .nan}`,* which no JSON answer can send. The batch
     refuses it; this door does not ask.
  5. *How far a note's YAML may expand has no limit,* so one hand-made note can use up the
     computer's memory. It was so before #1933. A refused map that holds itself takes the same
     way in, through the refusal's message. The remedy is one limit where a note is parsed, ruled
     on 2026-12-28 as a small security pull request of its own after the arc. **Done 2026-12-29
     (#1935):** such a note is refused where it is parsed.

**Lesson:** "it ends the sync" was the find, and what it leaves behind was the larger half. The
second sync of the same vault showed the copies; the first shows a vault that looks half stored.

## Row 9, measured (2026-12-28, #1934)

`main` was at `6a98e3a7c`. Text only: documents, docstrings and comments. No field, statement, mark
or behaviour changes: the class holds 148 fields and the same 47 staged marks.

- **The promise, measured first.** The 148 fields were deleted at once from `UserContext`, and from
  `RichUserContext` where it narrows them, in a scratch worktree, and `mypy .` run over 2,853
  files. With nothing deleted: no error. With all deleted: 2,356 errors in 186 files, 1,762 of them
  an attribute the class does not have, 586 a keyword it does not take, and 8 that follow from one of
  those. Each site was sorted into written by the build, read in production, or in a test, and
  joined with a census of the same names as attributes, keywords and strings.
- **The probe sees both ends.** Five fields whose writer and readers were known
  (`current_task_focus`, `goal_deadlines`, `entities_rich`, `is_blocked`, `completed_event_uids`)
  were deleted alone, and the sites were the same as in the run of all 148: 9, 11, 65, 18 and 11
  attributes, 1, 3, 0, 3 and 0 keywords. No access on a receiver named like a context was missing
  from mypy's list.
- **The 148.**

  | Class | Count | Which |
  |---|---|---|
  | Written, and read in production | 94 | three of them are read by name (`dual_track_checkins`, `knowledge_checkins`, `entry_knowledge_applied`), the rest by a typed access |
  | Written, read by the build alone | 2 | `mastery_timestamps`, `task_blockers` |
  | A constant: read, written by nothing | 2 | `context_version`, `cache_ttl_seconds` |
  | The user's identity: written, unread, kept by the ruling | 3 | `username`, `email`, `user_role` |
  | Staged, no writer | 19 | six are read in production, and each reader gets the default: `domain_progress`, `velocity_by_domain`, `learning_velocity_by_domain`, `principle_alignment_by_domain`, `time_invested_hours_by_domain`, `life_path_milestones` |
  | Staged, written and unread | 28 | the register, [Staged Context Fields](../staged-context-fields.md), says where each is listed |

  So the promise holds: each field without a mark has a writer and a reader, but for the seven in
  the second, third and fourth rows, which the class's docstring now names. No mark was missing and
  none was stale.
- **Two of the 94 have a reader no route reaches:** `this_week_task_uids` and `completed_path_uids`,
  read by the profile-hub stats alone, as ruled on 2026-12-22.
- **The depths.** 67 fields are written by both builds and 59 by the rich build alone. The other 22
  are the 19 with no writer, the two constants, and `last_refresh`, which the cache stamps.
- **The methods.** The class has 40. Seven have no production caller: three `…_or_empty` accessors,
  registered as staged, and four that are not registered (`get_events_for_habit`,
  `get_principle_guided_choice_counts`, `get_principle_choice_satisfaction_avg`,
  `get_recent_principle_aligned_choices`).
- **What the texts said that the code does not do.** The class's docstrings let two scores be
  changed outside the build, where the cache's stamp is the one write; they pointed here for
  fields with neither a writer nor a mark, of which there are none; and they gave four keys of the
  rich items under other names. [UNIFIED_USER_ARCHITECTURE.md](../../architecture/UNIFIED_USER_ARCHITECTURE.md)
  called a new field a one-file change, gave line counts that had drifted, and put three populators
  at a depth they do not run at. The skill said the daily plan calls no accessor that refuses a
  standard context; it calls one. Each now says what the code does, and that page has a section on
  what a field is and what adding one takes.
- **The registry rule** is in one wording in `CLAUDE.md`, the builder, the statement file, the
  architecture page and the skill: a new read family is a new registry entry, and a key on a row a
  statement already projects may join it while the plan-cache guard passes.
- **Found and not fixed.**
  1. *The linter's copy of the rich-only fields is one short.* SKUEL018 lists seven of the eight
     (`principle_choice_satisfaction_avg` is missing), so a direct read of that one is not flagged.
     Its comment says `test_user_context_rich_only_drift.py` holds the two lists together; the test
     compares the class with the populator and never reads the linter's.
  2. *Five places build a `UserContext` by hand from the user's uid*, four in
     `adapters/inbound/orchestration_routes.py` and one, for a service given no user service, in
     `core/services/lifepath/lifepath_service.py`. Such a context holds the default in the fields a
     build would fill.
  3. *`is_rich()` has no production caller.* Its tests call it.

**Lesson:** most of what was false was a count or a list copied from the code: lines, fields,
reads, keys. Where a page named the one place that holds the list, there was nothing to correct.

## What the arc leaves

**The class.** `UserContext` declared 161 fields when the arc began and declares 148. 94 are written
and read in production, 47 are staged and say so where they are declared, and the
other seven are two the build alone reads, two constants, and three identity fields of the user's
([§ Row 9, measured](#row-9-measured-2026-12-28-1934)). Fifteen fields are gone. Two are new:
`completed_event_uids` and `pending_daily_habits`. Nineteen that production code read as their
default, for every user, have a writer. A field added now has a writer and a reader in the change
that adds it, or a mark and a row in the register.

**What a learner sees that they did not.**

- *The sidebar.* The Goals dot turns red for a goal at risk (#1906), the Events dot yellow for a
  missed event, and the Choices badge counts the decided choices in its total (#1908). The
  Principles dot turns red when more choices went against a principle than were informed by one
  (#1920).
- *A focus.* A task's page and a goal's page have a button that makes it the focus, and the header on
  Insights and the six activity lists names the focus task (#1922).
- *A choice's page* has a "Principles" section with two lists, "Informed by" and "Went against"
  (#1920), and a log of dated reviews (#1921). A principle's page lists the choices that went
  against it (#1920).
- *"What fits right now?"* offers a habit only when it is due today and not done (#1901), and the open
  tasks due today by priority (#1906), each marked against the time the calendar's events leave
  (#1904).
- *"What unlocks the most?"* no longer counts a Ku the learner has mastered as held back (#1905), and a
  Ku marked Understood is a mastered one (#1914).
- *"What should I learn next?"* offers a Ku in study (#1914), and calls a prerequisite pending until it
  is mastered (#1917).
- *"What helps many things at once?"* counts a decided choice as completed (#1908).
- *"Am I living toward my life path?"* reads the choices made with a principle (#1908) and against one
  (#1920), and mastering knowledge raises its Momentum or leaves it (#1913, #1916).
- *The search page's banner* counts what is left of today: tasks due or overdue, events, and daily
  habits not yet done (#1899, #1919).
- *Goals.* A goal exactly on its pace reads as on track (#1906).
- *Analytics.* The goal figures read each goal's progress and pace (#1907), a thing is in a period when
  its life overlaps it (#1912), "Reviewed" counts the choices reviewed in the period (#1921), and a
  report can be downloaded (#1915). Opening one writes no file on the server (#1911).
- *The calendar* shows a habit older than a hundred others (#1901), and a habit completed for a day is
  done on that day in the learner's zone (#1902).
- *A refused form* for the life-path vision or an activity gives its reason on the page it was sent
  from, with the text still in it, and a reload no longer offers to send it again (#1925).
- *A new life path* shows at the next page, where the earlier one could stay for five minutes (#1931).
- *A shared browser.* The offline copies and the kept pages of an account go when it signs out
  (#1923, #1924), and what it typed on a signed-in page and did not send is not put back for the
  next account (#1926).
- *A vault.* A choice's file can name a principle the choice went against, and an old line no longer
  undoes a move made in the app (#1932). A date inside a map in a note no longer ends the sync
  (#1933).

Behind doors no page calls, the daily plan (`GET /api/context/next-action`) offers a daily habit
only while it is due and not done (#1899, #1901) and withholds a task by the knowledge it requires,
not by what it practises (#1918). At the FULL tier the model behind Askesis is told when a
prerequisite blocks the learner or the day is full (#1900, #1904) and, for a question about
learning paths, which path they are on (#1913).

**What waits, and where.**

- The 47 staged fields: 27 in [Staged Context Fields](../staged-context-fields.md), each with the door it
  waits on; 11 in [Per-Domain Progress Design](../per-domain-progress-design.md); 8 in
  [Assigned Exercises After ADR-091](../assigned-exercises-after-adr-091.md); and
  `life_path_milestones` in [its own case file](../life-path-milestones.md).
- A choice's reviews written in its file: [designed, not built](../choice-reviews-from-a-file.md).

**Three small changes ruled for after the arc,** each a pull request of its own.

1. The CSRF token is bound to the session (ruled 2026-12-26). **Done 2026-12-29 (#1937)**
   ([COOKIES_AND_CSRF.md](../../security/COOKIES_AND_CSRF.md)): before it, the token stayed the browser's
   through every sign-in ([§ No signed-in page answers a POST with a whole document, measured](#no-signed-in-page-answers-a-post-with-a-whole-document-measured-2026-12-26-1925)).
2. One limit on how far a vault note may expand when its YAML is read, where a note is parsed (ruled
   2026-12-28; security). **Done 2026-12-29 (#1935)** ([§ A value inside a map in a vault note, measured](#a-value-inside-a-map-in-a-vault-note-measured-2026-12-28-1933),
   "Found and not fixed", 5).
3. A visible sign when a form sent by htmx cannot reach the server (ruled 2026-12-26), after the CSRF
   one ([§ No signed-in page answers a POST with a whole document, measured](#no-signed-in-page-answers-a-post-with-a-whole-document-measured-2026-12-26-1925),
   "Found and not fixed", 5).

**What the rows found and did not fix.** Each section's "Found and not fixed" list is kept in the
arc's to-do file, with what was measured.

## Left out, on purpose

- The per-domain progress block's design ([its case file](../per-domain-progress-design.md)), the
  capacity design, and how Askesis speaks to a user: each staged, each its own later decision.
- The six submission counters and the two assigned-exercise counters: held for the designs
  already owed ([assigned exercises after ADR-091](../assigned-exercises-after-adr-091.md)).
- `life_path_milestones`: [its own case file](../life-path-milestones.md).
- A check that every context field has a writer. A new test is machinery and is asked the four
  questions; the type probe is repeatable by hand, and the arc ends with no writer-less field
  that is not marked. Raised again only if one reappears.
- The methods on the class: 39 when the arc began, 40 now. Four accessors have no production
  caller and no registration (`get_events_for_habit`, `get_principle_guided_choice_counts`,
  `get_principle_choice_satisfaction_avg`, `get_recent_principle_aligned_choices`); they are
  filed, not built.
