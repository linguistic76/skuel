---
title: "ADR-087: Status-Guarded Conditional Writes"
updated: 2026-12-07
status: accepted
category: decisions
tags: [adr, decisions, concurrency, status, completion-stamp, neo4j, write-path]
related: [ADR-030, ADR-066, ADR-044]
related_skills: [activity-domains, neo4j-cypher-patterns, pytest, python]
---

# ADR-087: Status-Guarded Conditional Writes

**Status:** Accepted
**Date:** 2026-08-24
**Deciders:** MCF
**Arc:** Conditional-write primitive (successor to cascade-idempotency #1126–#1136).
**Migration:** complete. Shipped in #1145 (primitive + protocol + `update_task`), #1147
(the Task completion doors), #1148 (the client-side ordering tail), #1149 (Goals / Events
/ Choices / Habits chokepoints) and #1150 (the goal-progress writers, the raw status
writers, and the deletion of the read-then-write form). Every status-bearing write in
`core/services/` now goes through `update_with_status_guard`; there is no second path.
**Related:** ADR-030 (node-lock sentinel, at-most-once execution), ADR-066 (typed update
intents), ADR-044 (Neo4j as a committed choice), `core/services/completion_stamp.py`.

## Related Skills

For implementation guidance, see:
- [@activity-domains](../../.claude/skills/activity-domains/SKILL.md)
- [@neo4j-cypher-patterns](../../.claude/skills/neo4j-cypher-patterns/SKILL.md)
- [@pytest](../../.claude/skills/pytest/SKILL.md)

## Context

Every status-bearing write in SKUEL is a read-then-write. The chokepoint reads the entity,
computes a verdict in Python — `is_completion_transition` / `is_reopen_transition` /
`is_repeat` / a terminal-state gate — and then issues a blind `SET n += $props`. The read
takes no lock, so two concurrent writers observe the same prior and both act on it.

Codex flagged this shape five times across the cascade-idempotency arc (#1127, #1128,
#1131, #1133, #1136). The concrete hazards:

- **The stamp invariant breaks.** `completion_date` is supposed to be non-null exactly
  when the task is completed. Today's Undo posts a reopen through
  `POST /api/tasks/{uid}/status` while the complete may still be in flight (the complete
  is the slower request — it reads the task and its relationships first). A complete that
  serializes *after* the reopen still holds the pre-reopen read, sees "already completed",
  declines to stamp, and writes `status=completed` with no `completion_date`.
- **`is_repeat` is approximate.** The cascade deliberately re-runs on a repeat completion
  (a repair path), and `is_repeat` is the seam that tells counting handlers to skip while
  recomputing handlers keep working. Derived from a pre-read, two concurrent completes can
  both report `is_repeat=False`, so a counting handler counts one task twice.
- **Terminal gates leak.** `_trigger_task` reads the status, finds it non-terminal, and
  writes `scheduled` — over a cancellation that landed in between.

The race is not theoretical at this shape. Measured on Neo4j 2026.06.0, four concurrent
completes on one node, 40 trials: **39 of 40 trials** produced two, three, or four writers
that each believed they had performed the first completion.

Three mechanisms were available and none fit. A bare compare-and-set
(`MATCH … WHERE n.status = $expected SET …`) evaluates its predicate lock-free, so it has
exactly the same defect — it narrows the window without closing it (the same latent
weakness `mark_engagement_terminal` carries today). `apoc.lock.nodes` is refused by
SKUEL001. An explicit transaction around a read and a write is what ADR-030 needed, but
only because appending inside a JSON string cannot be expressed in Cypher.

## Decision

**One primitive, on the universal CRUD mixin: `update_with_status_guard`.** The write
statement itself captures the prior status *under the node's write-lock*, applies
caller-supplied patches selected by that prior, and **returns the prior**. Services derive
every verdict from the returned prior using the same pure helpers they already call.

1. **Prior-status-return is the contract.** `StatusGuardedOutcome` carries `applied`,
   `prior_status`, and `entity`. `is_completion_transition(outcome.prior_status, changes)`
   and its reopen mirror are unchanged functions — only their argument became exact. This
   is what makes `is_repeat` exact by construction (`not is_transition`) instead of
   duplicating completion semantics anywhere new.

2. **Conditions are set-membership of the prior, nothing more.** The caller always knows
   the TARGET status before the write; only the PRIOR is unknown. So `StatusWriteGuard`
   holds three knobs — `refuse_if_prior_in`, `patch_if_prior_in`, `patch_if_prior_not_in` —
   and the backend never needs to know what `completed` means. Completion semantics stay
   in `core/services/completion_stamp.py`.

3. **Lock before read.** The statement's first `SET` writes a `_sg_lock` sentinel, which
   acquires the node's exclusive write-lock; every clause below runs under it, and the
   sentinel is removed in the same statement so it never lingers. This is ADR-030's
   mechanism in single-statement form. A unique token per call keeps it a genuine property
   write that no same-value optimization can elide.

4. **One auto-commit statement, no managed retry.** Unlike ADR-030's JSON append, the
   conditional merge is fully Cypher-expressible, so no Python runs between the read and
   the write and no explicit transaction is needed. Execution goes through `_run_single`
   (`session.run`) — at-most-once, the same duplication-vs-loss ruling ADR-030 made: a
   statement whose commit outcome is unknown is never sent again. A transient surfaces as a
   `Result.fail` the caller propagates, never a silent re-run whose returned prior would
   misreport the verdict. One failure has a known outcome: a statement the server ended with
   `DeadlockDetected` committed nothing, so the driver wrapper sends it again, and the prior
   it returns is the one read under the lock on the send that landed (amended 2026-12-05,
   below).

5. **Guarded-out is an outcome, not an error.** `applied=False` means the prior was in the
   refuse set and the node is untouched. Not-found is the error. Guard evaluation happens
   after the `MATCH`, so a returned row proves existence and no row proves absence — one
   query leg distinguishes them.

6. **The protocol grows on `CrudOperations[T]`.** Every domain protocol already extends
   `BackendOperations[T] → CrudOperations[T]`, the implementation lives once on
   `_CrudMixin`, and the guarded write is a peer of `update` — the one way a status-bearing
   write is done (One Path Forward). `StatusWriteGuard` / `StatusGuardedOutcome` live in
   `core/models/update_contracts.py` beside the other write-path value types.

## Mechanics

```cypher
MATCH (n:{label} {uid: $uid})
{default filter clause}
SET n.`_sg_lock` = $lock_token          -- takes the node write-lock BEFORE the read
WITH n, n.status AS prior
REMOVE n.`_sg_lock`
WITH n, prior, coalesce(prior, '') AS prior_key
WITH n, prior, prior_key,
     (NOT prior_key IN $refuse_statuses
      AND (size($require_statuses) = 0 OR prior_key IN $require_statuses)) AS applied
SET n += CASE WHEN applied THEN $updates ELSE {} END
SET n += CASE WHEN applied AND prior_key IN $patch_in_statuses THEN $patch_in ELSE {} END
SET n += CASE WHEN applied AND NOT prior_key IN $patch_not_in_statuses
         THEN $patch_not_in ELSE {} END
RETURN n AS node, prior AS prior, applied AS applied
```

Parameter defaults make every unused knob a no-op: `refuse_statuses=[]` never refuses,
`require_statuses=[]` demands nothing (the explicit `size(...) = 0`, since an empty
requirement must not read as "no prior qualifies"), `patch_in_statuses=[]` makes `x IN []`
false, and `patch_not_in={}` makes the always-true `NOT x IN []` branch merge nothing. `prior_key = coalesce(prior, '')` gives null-safe
membership; the raw `prior` is what comes back, and mapping an unrecognized value to
"absent" stays with `_coerce_status` at the service.

**Two gates, and the second is a precondition.** `refuse_if_prior_in` names the priors
that refuse; `refuse_unless_prior_in` names the only ones that pass. Some rules are
satisfied by exactly one prior — "a completion stamp requires a completed entity" — and
enumerating its complement would both miss a node carrying NO status property (a vault
file can erase one; the coalesced `''` is outside every enumeration) and go stale the day
an `EntityStatus` member is added. Guard the precondition, not the enumeration.

`updated_at` is stamped Python-side into `$updates`, so it rides the same conditional merge
and a guarded-out write leaves the node byte-identical. All three payloads pass through
`to_neo4j_patch`, so storage shapes match every other write (dates and datetimes persist as
ISO strings — **the writer decides the storage type**, and computing a stamp in Cypher would
quietly change it) and a `None` survives to `SET n += {field: null}`, which REMOVES the
property. That null-merge *is* the reopen clear.

**A patch derived from state around the node is the same statement, one transaction
later.** `update_with_status_guard` writes a patch its caller already decided. A goal's
tally recompute cannot decide its patch before the write: the figure is a count of
contributing tasks and events, or of linked habits, and a count taken before the goal is locked goes stale while the write
waits for the lock. So `_CrudMixin._recompute_with_status_guard` runs three steps in one
explicit transaction: the lock-first `SET` of the same `_sg_lock` sentinel, the domain's
state read, and then, after a pure Python planner turns both into `(updates, guard)`, the
statement above, which removes the sentinel. A planner that declines rolls the transaction
back. The callers are `GoalsBackend.recompute_progress_from_contributions` and
`…_from_linked_habits`, and `rewrite_under_lock` on every backend (`CrudOperations`), whose
planner reads the locked node alone and runs no state read: a choice's options and decision, a
principle's expressions and reflection history, an Askesis conversation count; the guard is evaluated
exactly as above. Only the moment the patch is
decided moves, to under the lock (goal-link arc PR 1b).

**Why the lock is load-bearing, measured.** 40 trials × 4 concurrent completes on one node,
Neo4j 2026.06.0: with the lock-first `SET`, exactly one writer saw a non-completed prior in
**40/40** trials. With the identical statement minus that one line, **39/40** trials produced
two to four such writers. The lock is the mechanism; the `CASE` merges alone are not.

**Amended 2026-12-04 — the teacher review writers read the status under the entry's lock.**
Three writers decide an entry's status in a statement that writes more than the entry, so they
are not patches the primitive can carry: `EntryReportBackend.create_report_node` (the report,
`submitted`/`active` → `completed`), `create_report_and_revised_exercise` (the revision request,
→ `revision_requested`) and `UserEntryBackend.approve_and_get_linked_kus` (the approval,
`revision_requested` → `completed`). The migration above never reached them, and each read the
status in its first `MATCH`, the lock-free compare-and-set this ADR rejects. Each now reads the
other nodes it needs as before, takes the entry's write lock where its first write was, through
one fragment (`lock_entry`, `query/cypher/learning_loop_fragments.py`: this ADR's `_sg_lock`
sentinel, set to a unique token and removed in the same clause), and reads the status once, from
the entry matched again by uid after the lock. The entry is matched twice because the second
match is bound after the lock, so no plan can read its status before the lock is held: matched
once, the revision request's plan read `submission.status` in a `CacheProperties` above the lock
and filtered on that read (on the test world, before more work was added to it). `tests/integration/test_review_writes_sent_at_once.py`
pins every writer's plan there, for a learner with no work before it, and after 40 of her
revision cycles: no operator before the lock reads the status.

Measured on Neo4j 2026.07.1, the first send's statement held open and the second seen waiting
on it: before, the report twice, the revision request twice, the approval twice and the report
with the revision request (both orders) each wrote twice — two reports, revisions numbered 1 and
2, the approval's event and mastery call made twice — and an approval that waited while the
student deleted the entry still returned a row and published its event for an entry that was
gone. After, each second send reads the status the first committed and is refused in a
sequential second send's words, and the approval against a delete returns no row. Twenty pairs
per writer sent at once through the HTTP doors with nothing held doubled 59 of 60 times before,
0 of 60 after (the same test module holds the held pairs, their sequential controls, the doors
and the deletes). Re-measured on Neo4j 2026.10.2 (2026-12-05), the figures hold — 0 of 60 through
the doors, and 6, 5 and 29 db hits under the lock before the first edge, flat after 40 more cycles —
and the live graph plans all three writers with the entry's lock before the status read
(`EXPLAIN`, 2026-12-05).

**Why the lock sits at the first write, not the top.** The student's share, unshare and delete
of the entry take its locks in the other order, so a writer holding the entry's node lock before
it writes the entry's first edge can deadlock with them, and holding longer deadlocks more often.
The db hits run under the lock before that edge, at the test world's size and after 40 more of
the student's revision cycles: `main` 1 and 1 (report), 0 and 0 (revision request), 24 and 24
(approval, which writes no edge on the entry: to the plan's end); the lock at the top 52 and
1,832, 95 and 1,872, 138 and 1,914, the supersession guard's scan of the student's entries
running under it; as built 6 and 6, 5 and 5, 29 and 29. Two hundred pairs sent at once
deadlocked as follows — the revision request against the student's delete: `main` 0, 1 and 1
(three runs), the lock at the top 2, as built 0 and 0 (two runs); the report against the
student's share: `main` 13, 10 and 9, the top 23, as built 17 and 21. With the two statements
released at the same instant: the revision request against a delete `main` 31, 19 and 28, the
top 84, as built 32 and 50; the report against a share `main` 11, 12 and 11, the top 41, as built
23 and 20. The deadlocks are `main`'s classes, with `main`'s cycle and victim (the student's
statement); the shape built adds none.

**The deadlock rate is accepted as measured.** The report against a share deadlocks about twice
as often as on `main`, and the revision request against a delete is at `main`'s level unless the
two are released together. No shape that takes the lock, then reads the status, then writes can
reach `main`'s single operator between the lock and the first edge — the lock, the sentinel's
removal, the second match and its filter are the floor. A doubled send leaves a state no order
of the two leaves (two reports, two revisions, the approval's event and mastery twice); a
deadlock ends one student statement and leaves nothing of it, and that statement is sent again
(the amendment below addresses the deadlock classes).

**The cost.** A send the status refuses now pays for the statement's reads before it is refused
— 81 to 145 db hits at the test world's size and 1,181 to 1,222 after 40 more of the student's
cycles on the entry's exercise, where the status in the first `MATCH` refused it for 2 to 13 — a
cost accepted for a send that is refused. The lock covers what each statement reads of the entry
after it; the supersession guard (`SUPERSEDED_COPY`) reads the student's copies in the entry's
lineage before it, which it does not cover.

**Amended 2026-12-05 — a statement a deadlock ended is sent again.** `TimedSession.run`
(`adapters/persistence/neo4j/timed_driver.py`), the one door every auto-commit statement
through the app's driver passes, sends a statement again when the server ended it with exactly
`Neo.TransientError.Transaction.DeadlockDetected`: up to four sends in all, after a pause drawn
between 10 and 30 ms and doubling each time, the last error raised unchanged; every other
error is raised at once. The kill reaches the caller when the result is read, not when `run`
returns, so each send reads its result whole (`result.graph()`) before handing it back. Each
statement sent again writes one log line (its head, the sends, whether it landed, the
seconds): INFO when it landed, WARNING when the sends ran out. An explicit transaction
(`begin_transaction`) is not sent again, and a driver-managed one is the driver's.

This keeps Decision 4. Its reason against a retry is an unknown commit outcome, and it stands
for every other failure. A `DeadlockDetected` kill's outcome is known: nothing committed.
Measured on `neo4j:2026.10.2`, six pairs (the report against the student's share and delete;
the revision request against her share, unshare, delete and turn-in), each gated on the entry
(on the exercise for the turn-in) until three kills per pair: in 18 of 18 kills the graph held
none of the killed statement's writes (no share edge, the entry not deleted, no entry for the turn-in), no event
of its kind was published, and the review write beside it committed. Inside an explicit
transaction a kill is different: after it, every later statement and the commit were refused
and the transaction's earlier write was rolled back, so one statement cannot be sent again
there. With the retry, in draws from the same probes — 15 gated pairs × 24 sends, 1,600 pairs
released together, 7 pairs × 60 in three passes, the six gated pairs × 16, and two smaller sets
(10 gated on the exercise, 60 doubled sends) — 385 statements were sent again, each landed on
its second send, none ran out, and no door or service answered an error; released together,
a statement sent again answered a median 45 ms after it was first sent (p95 59 ms, max
191 ms). The review writers' pins above held, 30 of 30. A review writer
sent again re-reads the status under its lock, so its verdict is the one-after-the-other
verdict.

The share door changed with it: a pass in which the store failed every write and refused no
target answers the store's error (503, its safe message) — it answered a 400 on `audience`
carrying the store's lock text — and a failed target's reason never carries the store's
text. `tests/integration/test_deadlock_victim_sent_again.py` makes each of the four acts the
victim of a real kill and holds it to what it does after the review write, one after the
other.

**Amended 2026-12-05 — an interaction's result is decided under its record's lock.**
`InteractionBackend.update_result_status_for_entry` moves an Interaction's `result_status`
forward only (ADR-051 Decision 5), a status of its own that no `EntityStatus` guard carries,
and it read that status in its first `MATCH`: the compare-and-set this ADR rejects. It now
takes the record's lock with the `_sg_lock` sentinel and reads the status from the record
matched again by uid after it, the review writers' shape on one node. Measured on
`neo4j:2026.10.2`, the first transition held open and the second waiting on it: of the 26
pairs that can both apply from one status, 21 left what no one-after-the-other order leaves
before, none after. The statement's db hits went from 10 to 14 or 17 beside one other record, and
from 2,007 to 2,011 beside 1,000 more (the first `MATCH` scans for the record either way), at
most 10 of them under the lock at every size. `tests/integration/test_interaction_result_sent_at_once.py`
holds the pairs and pins the plan.

## Consequences

- `is_repeat` becomes exact by construction rather than approximate. *(Amended 2026-09-12: the explicit-complete cascade — the only publisher of a repeat — was retired with the one-completion-door arc; `update_task` is the sole complete door, every publish is transition-gated, and the field is gone.)*
- The status chokepoints move backend-direct, off `CrudOperationsMixin.update`'s double
  read. The generic mixin stays the non-status seam and is untouched.
- `BaseService.update_status` is **deleted** — zero production callers, and a status write
  now belongs to the domain chokepoint that owns its guard.
- `completion_transition_patch` (the read-then-write form) is **deleted**. It and
  `status_transition_guard` coexisted through the migration, sharing one validated front
  half (`_stamp_target`) so the legality check and the authority rule could not drift
  while sites moved one at a time; the Python-side form went with its last caller (PR-4).
  What survives that split is `validate_status_target` — the legality check on its own,
  for the one chokepoint (Principle) that has nothing to stamp. There is now no way to
  decide a status transition from a status read before the write.
- **A raw status writer is not exempt.** Four writers set a status outside their domain's
  chokepoint — the three goal-progress writers plus `complete_milestone`, which derive
  completion from a progress recompute rather than from a caller's status target — and
  three more (`unblock_task_if_ready`, `make_decision`, `miss_habit_event`) which write a
  non-completion status directly. All seven now write through the primitive. The progress
  writers keep their target derivation in Python (a statement about the NEW state) and put
  only the "…and not already completed" half in the guard; the other three carry either a
  terminal refuse-set or the shared reopen clear, so none of them can strand a completion
  stamp on a non-completed entity.
- **Two domain rules migrated whole, not just the stamps.** A rule whose verdict depends
  on the prior status is the same staleness class this ADR closes, so where the rule's
  other half is caller-side knowledge it moves into the guard:
  - Goals' **reopen progress reset** rides the guard's prior-conditional patch alongside
    the stamp clear, because both condition on "was it COMPLETED?". Note the stamp patch
    is *absent* when the caller supplies its own `achieved_date` (the authority rule is
    about the stamp field, and says nothing about progress), so the reset constructs that
    patch when needed rather than merely extending it. **Amended 2026-11-12:** the reset
    applies only where the percentage is the whole measurement; a goal whose figure has
    another writer (task, habit, milestone, numeric) takes that writer's figure on a
    reopen instead, via `GoalReopened` (`docs/domains/goals.md` § "A reopened goal keeps
    the figure its measure gives").
  - **Amended 2026-09-07 — the authority rule needed a floor.** Standing the guard down
    whenever the patch carries the stamp field left a hole: a patch that set a *non-null*
    stamp alongside a non-completed status kept the stamp AND skipped the reopen clear,
    stranding a completion stamp on an open entity. `_refuse_stranded_stamp` now refuses
    that patch shape outright: a patch that sets a non-null stamp while NAMING a status
    other than `completed`. Clearing (`None`) and re-dating a finished entity both stay
    legal, so the authority rule keeps the cases it exists for.

    Scoped to patches that name a status, which is the whole of what is judgeable
    without reading the node. Demanding the status instead would be unsatisfiable rather
    than strict for Choice, whose update request exposes `completed_at` and no status
    field. The other half — a patch naming no status, which resolves against a prior only
    the write can see — is closed by the amendment below.

    **Amended 2026-09-07 — the bare-stamp half is closed at the write.** A patch that
    carries a non-null stamp and names NO status (`PUT /api/tasks/{uid}` with
    `{"completion_date": …}`; every `ChoiceUpdateRequest` that touches `completed_at`)
    resolves against whatever status the node holds, so it is judged by the write:
    `_bare_stamp_gate` hands it `refuse_unless_prior_in={completed}` and the five
    stamping chokepoints convert the resulting `applied=False` into a validation error
    naming the status the write actually saw (`stranded_stamp_error`).

    **A refusal, not a silent clear** (ruled 2026-09-07). The write could equally have
    dropped the contradicting stamp with a `patch_if_prior_not_in` — one function, no
    contract change — and that is what the vault door and `TaskUpdateRequest` do when a
    status IS named ("status wins"). It is the wrong answer here because the stamp is the
    caller's ONLY edit: discarding it and answering 200 tells them nothing. The cost
    accepted with the ruling is the `applied=False` → error conversion at five seams,
    which `ChoicesCoreService.update_choice` already had for decision immutability — and
    which now has to disambiguate, since a decided choice edited with a bare stamp
    trips both gates (immutability is voiced, being the broader refusal).

    **The rule demands a PRIOR, not a status in the same patch**, and that is what makes
    it satisfiable at every door: `ChoiceUpdateRequest` exposes `completed_at` and no
    status at all, so the same-patch form would have been unsatisfiable there rather than
    strict — the mistake #1297 made and pulled back. The message names both remedies for
    the same reason. Habit is the one stamping domain no door can reach: `HabitUpdateIntent`
    carries no `completed_at`, so its seam reads `applied` for the contract, not a live rule.

    **Amended 2026-09-07 — the vault door's first ingest is closed.** A file authored
    `status: in_progress` beside a leftover `completion_date:` stranded a stamp on its
    very first ingest, where a create has no prior and no transition exists to read. The
    ingest door's clear is no longer gated on a transition out of `completed`: it fires
    on any entity the write leaves NOT completed while a stamp sits on it
    (`classify_ingest_status_transitions`, `IngestStatusTransitions.stamp_clear_uids`).
    The status the entity ends up holding — the file's when it declares one, otherwise
    the prior — is knowable for a create, which is why this half was reachable and the
    app-side one is not. Refusing the file was rejected: the vault is the source of truth
    for user data, so the door tidies the line rather than rejecting the note.

    It lives on `status_transition_guard` and **not** on the shared `_stamp_target`:
    `validate_status_target`'s callers ask only whether a status is legal for the type,
    and the ingestion validator is one of them — a vault file carrying a stale
    `completion_date:` beside an open status must be ingested and cleaned, never
    refused.
  - Choices' **decision immutability** becomes a `refuse_if_prior_in`. Which fields an
    update touches is known before the write, so only the prior-status half is left for
    the write to decide. It is still checked against the advisory pre-read as a fast
    path — that check can only ever be stale in the harmless direction, since no door
    moves a choice back out of a decided status, while the direction that matters is
    real: `make_decision` moves a DRAFT choice to ACTIVE with a raw write that never
    passes through the chokepoint.

    **Amended 2026-11-09 — the rule moved under the lock whole.** Once a decided choice
    may be closed and reopened (ruled 2026-11-08), the rule is "a choice with a decision
    recorded keeps its type and never goes back to draft". That reads `decided_at`, and a
    prior-status set cannot: an archived decided choice and an archived undecided one share
    a status. `update_choice` now plans its write from the choice under its lock
    (`rewrite_under_lock`, over `_recompute_with_status_guard`), asks
    the rule of that choice, and takes no pre-read; the bare-stamp gate stays a guard
    condition, reported as `applied=False`.
- **Moving a chokepoint backend-direct takes `_validate_update` off the path.** The
  facades route the generic CRUD to these methods, so the inherited
  `CrudOperationsMixin.update` hook is the *only* thing that was running the domain rules
  — and it stops running once the write leaves the mixin. Every migrated chokepoint calls
  the hook explicitly, and each has a test pinning that its rules still fire and still
  refuse. This is the "correction #14" class: a rule that has no caller fails silently and
  looks like it passed.
- **`today.js`'s request queue stays** (at the time; the bundle was retired with the day-view arc D.1, 2026-09-12 — the day is server-rendered and posts through HTMX), and was completed rather than retired. The
  primitive makes each write's verdict exact under any interleaving; it cannot ORDER two
  opposing HTTP requests, and no server-side guard can decide which of two the user MEANT
  to win. A reopen that lands before an in-flight complete still leaves the task completed
  under a card reading "not done" — the #1133 P1 hazard the queue exists to prevent.
  Verdict correctness and request ordering are different problems needing different
  mechanisms. The queue was also one-directional — it chained the reopen behind the
  complete, but not a *re-complete* behind the reopen — and is now keyed per task
  (`_pendingWrites`), which orders opposing writes to one task without serializing
  different tasks behind each other's cascades.

## Scope

Deliberately **out**, by name:

- **Counter races** — habit streak read-modify-write, duration-calibration EMA, goal
  progress accumulation. A numeric read-modify-write needs an increment-style or lock
  primitive, not a status guard. Registered in `docs/roadmap/deferred-work.md`.
- **Non-status guards** — the Principle strength old-value read, past-event immutability,
  ownership checks. Advisory reads stay advisory.
- **Relationship-edge CAS** — `mark_engagement_terminal` and `remove_attendee` guard on
  edge properties, a different seam. `mark_engagement_terminal`'s `WHERE`-clause CAS has
  the lock-free weakness described above; it is documented here and **not** fixed by this
  arc.
- **An Interaction's `result_status`** keeps its own statement,
  `InteractionBackend.update_result_status_for_entry`. It is ADR-051's pipeline status, not
  `status`; its table is `InteractionResult.allowed_from()`; and the record is found by the
  entry it records (`source_entity_uid`), not by uid. The statement takes the record's lock with the same sentinel and reads the status under it
  (amended 2026-12-05, above).
- **Principles' own chokepoint.** Its gate is target-only legality (`valid_statuses`),
  which is prior-INdependent, so no read-then-write race exists there. Migrating it would
  be uniformity theater. It calls `validate_status_target` for that legality check alone —
  the successor PR-4 extracted when it deleted the read-then-write form, since Principle
  has no completion field and never had a patch to apply. Confirmed by MCF, 2026-08-24;
  the reason is stated at the site so a future reader meets it there rather than reading
  the exception as an oversight.
- **The three raw writers keep their raw shape.** `make_decision`, `miss_habit_event` and
  `unblock_task_if_ready` were NOT routed through their domain chokepoints — each exists
  precisely because it publishes an event with provenance the generic update contract
  cannot express. They were routed through the *primitive* instead (PR-4), which is the
  narrower change: they gain the write-time stamp guarantee without inheriting a
  chokepoint's validation and events. `make_decision` remains the concurrent writer that
  makes Choices' decision immutability a question for the locked choice (amended
  2026-11-09, above).
- **ADR-030's check-in store** stays exactly as it is.

## Alternatives rejected

| Alternative | Why not |
|---|---|
| `MATCH … WHERE n.status = $expected` CAS | Evaluates lock-free; measured 39/40 failing trials. Narrows the window, does not close it. |
| Explicit transaction around read + write | ADR-030 needed one because a JSON append is not Cypher-expressible. This condition is, so no Python runs between read and write. |
| `apoc.lock.nodes` | Refused by SKUEL001 (APOC is scoped to `apoc.meta.*`). |
| Compute the stamp in Cypher (`date()`) | The writer decides storage type; a Cypher-side stamp would silently persist a native temporal where every other writer persists an ISO string. |
| A narrow ISP protocol for guarded writes | The guarded write is a peer of `update`, implemented once on the universal mixin, and every domain protocol already reaches `CrudOperations[T]`. A second protocol would be a second path. |
| Managed-retry execution (`execute_write`) | A retry after an unknown commit outcome could re-run the statement and return a prior that misreports the verdict. At-most-once is the correct trade, as in ADR-030. The reason stands for every failure but one: a `DeadlockDetected` kill of an auto-commit statement has a known outcome (nothing committed), and that statement is sent again below the backend (amended 2026-12-05). |
| One lock order for the student's acts (the entry's lock first in the share, unshare, group share and unshare, submission and cascade-delete statements; the exercise's in the revision writer) | Measured on `neo4j:2026.10.2` (draws, 60 pairs a pass): it leaves the revision request against a turn-in (7 to 18 of 60 sent together in draws from two sessions, against 8 to 12 without it, until the exercise's lock is also taken before the student's) and the student's delete against a turn-in (26 to 55 of 60 released together on a sparse exercise in draws from two sessions, against 59 without it: the cascade delete does not know an entry's exercise, so it cannot take that lock first), adds 3 to 4 db hits to seven student statements, and nothing holds a future writer of an entry to the order. Revisit if the retry's log line shows retries are frequent. |
