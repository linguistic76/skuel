---
updated: 2027-01-01
---

# Working Through an Arc

**Purpose:** Record how a piece of work too large for one pull request is carried from a plan to
its last merge: which files hold it, who starts each PR, what a PR session owes the next one, and
what happens to a problem a PR sees and does not fix.

An **arc** is a run of PRs toward one goal that was ruled before the first PR: a migration, a
retirement, a backlog. One PR's own lifecycle (CI Gate, the review, the consideration note, the
merge) is [PR_WORKFLOW.md](PR_WORKFLOW.md); this page is about the sequence.

The rule under all of it: **one PR per fresh context.** A session that has built and merged one PR
carries that PR's detail and its dead ends. The next PR starts clean and reads what it needs from
files. Everything below exists so that a fresh context can pick up the arc from the repository
alone.

---

## The files

| File | Where | What it holds | Who writes it |
|---|---|---|---|
| **The ledger** | `docs/roadmap/` (tracked) | The goal, Mike's rulings, one row per PR with a **Status** column, and what each finished row measured | The session that builds a row, in that row's PR |
| **The decision** | `docs/decisions/` (tracked), when the arc has one | The ADR the arc carries out | A row's PR, only where the row shows a statement false |
| **A kickoff per PR** | the gitignored plans folder | Everything one fresh context needs for one row: what to read, where things stand (each figure dated), what to check before changing anything, the order of work, the standing rules, what to record at the end | The session that finished the row before it |
| **The to-do file** | the gitignored plans folder | The findings rule, and every problem the arc saw and did not build | One writer (below) |
| **The orchestrator file** | the gitignored plans folder, orchestrator mode only | The procedure, each row's bindings, the stop rules, one lesson per finished row | The orchestrator |

A plan starts in the plans folder and its ledger graduates to `docs/roadmap/` in the arc's first
PR, because later PRs, tests and docs will need to cite it and nothing tracked may cite the plans
folder (CLAUDE.md § Documentation Architecture). The kickoffs, the to-do file and the orchestrator
file stay untracked: they are working notes, free to be wrong, and nothing tracked names them. When
the arc ends, the ledger moves to `docs/roadmap/done/`.

**The ledger is the only place that says where the arc stands.** A session finds its work by
reading it and taking the first row whose Status is not done. A figure in a ledger or a kickoff is
dated and is a hypothesis: re-measure it before relying on it.

---

## Two ways to run it

Both give each PR a fresh context. They differ in who starts it and who merges.

### By hand: Mike starts each PR

Mike opens a new session and says "read the kickoff and do it". That session builds, reviews,
merges and records its own PR, then writes the next row's kickoff. Every tool call is visible in his
terminal and he can steer it. This is the default.

### Orchestrator mode: one session starts every PR

Mike starts **one** fresh session with the orchestrator file's kickoff prompt. That session is the
orchestrator. It does not build. For each row it spawns one fresh builder, waits, checks the
result, merges, records, tells Mike what happened, and goes on to the next row without waiting for
him.

Orchestrator mode is **Mike's choice for one arc**, not a standing default: a builder runs out of
his sight, and he sees only what the orchestrator relays. He can still watch a build from another
terminal, because the builder works in the shared tree: `git status`, `git diff`,
`git log main..<branch>`, and the PR itself.

It has run in four arcs: the calendar act-from arc (2026-08-02), the rest of the signal arc
(2026-09-04, #1248 to #1254), the bootstrap-typing residual rows (2026-11-29 on, #1738 to #1740 and
after), and the DTO tier retirement's stages 1 to 6a (2026-12-15 and 16, #1837 to #1843). The DTO
arc went back to by-hand for its later stages.

**When it suits:** rows that are ruled, independent enough to build one after another, and
checkable by reading a diff and re-running commands. **When it does not:** a row whose first job is
a design question for Mike, or one where a page has to be opened and looked at with him.

---

## What every PR session owes, in either mode

1. **Start clean.** `main` checked out and pulled, a clean tree, `main`'s CI green. Branch first.
2. **Read** the kickoff, the ledger, and what the kickoff names. For a change to how SKUEL uses a
   technology, start from that technology's own documentation; where it does not state a
   behaviour, write "not stated".
3. **Re-measure and census** before editing: every figure handed over, and every declaration,
   writer and reader of what the row changes (code, tests, docs, skills). Say where the census
   differs from the ledger, and correct the ledger in this PR.
4. **Tests first where behaviour changes**, proved red on old source. A control is made to fail
   once on purpose.
5. **The gates:** `./dev quality`, the unit tier (whatever CI will run: its test jobs are filtered
   by path, and unit tests read docs), and the integration tier by the arc's rule (the files the change touches, or the whole
   tier alone on the laptop when versions move). Never the unit and integration tiers together on
   the laptop.
6. **The review and the merge**, by [PR_WORKFLOW.md](PR_WORKFLOW.md): the Codex review by script
   after the final push; one "Review consideration" note that answers each finding of the review
   of the final head, read from the reviewer's own comment (a check's colour says a review ended,
   not what it found); the stopping rule; `./dev pre-merge`; the bare merge command. Where the
   note lists checks as passed, that list is read from `gh pr checks` when the note is written.
7. **Sort the finds** by the findings rule below.
8. **Record:** the row's Status and measurements in the ledger (in the PR), one lesson, the next
   row's kickoff, and the memory index's line for the arc.

After the merge, read `main`'s own CI run to its end before calling the row done, and before
the next merge: CI cancels a run still in progress on `main` when `main` takes another push
([PR_WORKFLOW.md § Merge policy](PR_WORKFLOW.md#merge-policy-gates-green--a-considered-review-means-merge-standing-2026-07-25)),
so a second merge made too soon leaves the first merge's run unfinished.

---

## Findings: what to fix, what to file

Every PR sees problems its row does not ask for. An arc that turns each one into a new row does not
end: one queue began as ten rows and reached 45. So a find is sorted by a fixed order, and what is
not built is written in **one** file, which is the one place to look for what the arc left undone.

A find comes from the session's census, from a test, or from a reviewer. Take the questions in
order; the first "yes" decides.

1. **Did this PR's change cause it or make it worse, or does the census show the ledger is
   wrong?** Fixed in this PR. This is the row's own work.
2. **Is it a small fix in a file the PR already edits, that does not change what the PR is
   about?** A wrong comment, a stale docstring, a dead import. Done in this PR. If such extras need
   their own test, or together pass about a tenth of the diff, the rest are filed.
3. **Does a later row of this arc own it?** It goes into that row in the ledger, in this PR.
4. **Does it need a decision the rulings do not hold?** A behaviour change, deleting something that
   may be staged, a new check or rule, a contract change. It goes to Mike in prose with a
   recommendation (in orchestrator mode the orchestrator decides it, by the
   [stop rules](#stop-rules)). Building goes on with whatever does not depend on the answer.
5. **Does it pass the threshold?** It gets its own PR between rows, in its smallest form.
6. **Otherwise it is filed.**

**The threshold** (confirmed by Mike, 2026-12-05). A find is built now only if one holds:

1. **Harm now to someone acting correctly:** a wrong answer or an error for a correct act, lost
   work, or reading or changing what they should not, on a path a person reaches today. Measured,
   not inferred.
2. **Cost that grows with users,** measured, behind a page or door people use.
3. **It blocks a row:** the row cannot be built or honestly verified without it.
4. **Mike names it.**

A reviewer's finding goes through the same order, and the stopping rule applies
([PR_WORKFLOW.md § When to stop](PR_WORKFLOW.md#when-to-stop-review-in-proportion-standing-2026-12-13)):
once the row's goal holds and is tested, Round 1 allows one bundled push for security issues,
regressions, and genuine defects in the lines this PR changed, and Round 2 is a hard stop except
for a security issue, data loss, or a clear user-facing regression. Answer every finding in the
consideration note, file only deferred items that clear the filing bar, and end the merge report
with **Filed in to-do:** and **Deferred, not filed (PR comment only):** bullets.

**An entry** says what, where (`file:line`), what was measured and what was only inferred, which
question it stopped at, and a suggestion (fix, design first, delete, leave). **One writer:** by
hand, the session; in orchestrator mode, the orchestrator, from the candidates a builder hands
back. Each merge report says how many finds were fixed in the PR, moved to a later row, filed,
raised to Mike, or passed the threshold. Nothing in the file is scheduled; Mike rules from it when
the arc ends.

---

## Orchestrator mode in detail

### The loop, per row

1. **Start clean** and read the ledger. Take the first row whose Status is not done.
2. **Write the builder's prompt** (below). Re-measure the facts you hand over.
3. **Spawn one fresh builder** and wait for it. Never a fork (a fork inherits the context the
   handoff exists to shed) and never two at once (they share one working tree). Nothing is
   reported to Mike when a PR starts: the report is the one after the merge.
4. **When it returns, apply the stop rules first.**
5. **Verify.** The PR's state, head and checks; the review names that head; CI Gate is green.
   Read CI's job list against the row's files. CI runs each test job only for the paths its
   filter names (the `changes` job in `.github/workflows/ci.yml` is the authority; this page does
   not restate it), and CI Gate accepts a job skipped that way. A job skipped that the filter
   says should have run is a finding. A job the filter rightly skipped is not, and then you run
   that tier yourself wherever the change could still reach it (unit tests read docs). Read the
   diff. Check each claim the PR adds against the code. Re-run the builder's proving commands. Run
   whatever the arc reserves to the orchestrator (the whole integration tier, when the arc says
   so). Confirm the ledger's Status cell names the PR and the tree is clean.
6. **Classify the finds** and write the entries. A finding that belongs in the PR goes back to the
   **same** builder by message, as a hypothesis to measure; a new head needs a new review.
7. **Merge:** `./dev pre-merge <N>`, then the bare merge command. Pull `main`.
8. **Record:** the row's lesson at the foot of the orchestrator file, the memory index.
9. **Relay report** to Mike, then the next row.

The orchestrator's check is the review of record beside Codex's. A builder's report is a set of
claims: the orchestrator re-runs the commands and does not take the report's word.

### The builder's prompt

A builder starts with nothing, so the whole prompt is passed inline. Five parts:

- **A. The brief.** "You build ONE PR and stop before the merge." What to read; branch from
  `origin/main` at a named commit; re-measure and census; tests first; the gates; the pre-review
  sweep of added lines; commit, push, open the PR, run the Codex review, answer its findings. It
  does not merge, does not edit the plans folder or memory, and cites neither from a tracked file.
- **B. The row,** copied from the ledger, with what the orchestrator measured (as hypotheses) and
  what it could not verify.
- **C. The rulings that bind the row, and what they do not give.** "Given" is ruled. Each "not
  given" names a neighbouring decision the builder must not take; needing one is a stop.
- **D. Notes from earlier rows:** what merged since the row was written, the test baselines, one
  lesson per finished row.
- **E. Operating terms:** whether the row is review-first (the builder hands back a table and a
  recommendation before building), the stop conditions, and the report: PR number, head, review
  rounds and what each found, census against the ledger, residuals, one lesson, and the exact
  commands that prove its claims.

Practical terms that have earned their place: the builder owns the tree until it hands back, and
hands back only when CI has finished and none of its own background work is running; a tool call
is capped at ten minutes, so the Codex review is waited on in bounded calls; probe scripts and
their outputs are kept where the orchestrator can re-run them; the live graph is read-only.

### Stop rules

The orchestrator reads a builder's report and decides. When the report raises something no ruling
holds, it decides on its own recommendation, records the decision and its reason in the to-do file
under "Decided on Mike's behalf", tells him in the relay report, and goes on (Mike, 2026-12-15). A
decision that would retire a staged capability or change what a page shows is made the conservative
way and flagged as the one he is likeliest to reverse. The orchestrator never asks him to confirm
a recommendation (Mike, 2026-12-30).

Two review rounds in a row that find a regression in the same place are decided the same way: the
orchestrator measures `main` and the PR and takes the better end, which is to merge with the
leftover filed or to take the failing part out. A known security hole or a new loss of a person's
data is never merged that way: that part comes out.

What still stops the run, because deciding does not fix it:

- `main`'s CI is red, or no reviewer has read a PR's final head;
- the same builder hands back unfinished twice;
- the row needs something only Mike can do or allow (each arc lists its own: a write to the live
  graph, a paid call, a sign-in), or a choice of product direction where the orchestrator has
  no clear recommendation;
- anything that would need a gate bent (`--admin`, a hand-applied label).

It does not stop for a find that is filed, a find the threshold passes (its own PR between rows,
named in the relay report), or a review round that is all wording.

A usage limit ends a run where it stands. Nothing is lost: the ledger says which row is next, and
the same kickoff prompt resumes it.

### The relay report

After each merge, at most twelve lines: the row, its PR and merge commit; what changed, in numbers,
against the ledger; each behaviour change and its measurement; the review (rounds, and how
significant the findings were, not how many); the finds by outcome; anything decided on Mike's
behalf; anything not verified; the next row.

### Models

Which model runs each role, and at what effort, is Mike's choice for each arc. He can change it
inside one, and the arc's own working notes name the current choice. The reason to split the roles
or not: the orchestrator's volume is low and its judgment is the review of record; the builders'
census, suites and review rounds are where the tokens go.

---

## What the workflow itself has taught

- **A kickoff is a set of claims.** Three reads a plan called "no caller" had one in the same file.
  Before trusting a "none" or an "every", read the code it speaks about.
- **Name what a row does not give.** A builder told that changing a neighbouring thing is a stop
  leaves it alone; one not told decides it.
- **Ask for the commands, not the conclusion.** A builder that hands back the exact commands
  proving its claims can be checked in minutes.
- **Say what a number is.** "Round 4 of 4" was read as a gate when it was a count.
- **Review-first pays on a deletion or a moved read.** A table of what each deleted thing held, who
  else holds it and which test proves it turned a 4,000-line deletion into three tests to move.
- **Write the consideration note's list of passed checks from the checks as they stand,** not from
  what is expected to pass. One note said the integration job had passed while it was running.
- **A fresh context is asked for at the end of a PR,** not in the middle of one.

---

## See also

- [PR_WORKFLOW.md](PR_WORKFLOW.md): one PR's lifecycle, the reviewers, the merge policy, the
  stopping rule
- CLAUDE.md § Documentation Architecture: the plans folder, `docs/roadmap/` and `done/`
- [Dependency catch-up](../roadmap/dependency-catch-up.md) and
  [DTO tier retirement](../roadmap/done/dto-tier-retirement.md): two ledgers in this form
