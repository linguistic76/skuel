---
updated: 2027-01-01
---

# PR-Based Development Workflow

**Purpose:** Explain *why* every change to `main` now goes through a pull request, what happens to a change along the way, and which checks actually gate a merge.

> **Operational reference:** how the workflows and reviewers are wired (and the exact `gh` commands to re-apply them) lives in [`.github/workflows/README.md`](../../../.github/workflows/README.md). This document is the *why* and the *lifecycle*; that one is the *how*. Read [GitHub Fundamentals](../guides/GITHUB_FUNDAMENTALS.md) first if branches/PRs/remotes are unfamiliar.

---

## Why we use PRs now

Until **2026-05-21**, changes landed on `main` directly — commit, push, done. That was fast, and for a small early codebase it was fine. It is no longer how SKUEL works.

The reason is structural, not bureaucratic:

- **SKUEL is built by a non-technical founder working with AI.** The code is largely AI-authored, and there is **no second human engineer** doing code review. The usual safety net — "another person reads it before it ships" — does not exist here.
- As the codebase grew (25 EntityTypes, strict type-safety invariants, a generic backend serving every domain), so did the cost of a silent regression slipping onto `main`.
- A pull request inserts a **mandatory mechanical gate before code reaches `main`** (the CI Gate check), and it is where the AI reviewers that stand in for the human reviewer SKUEL doesn't have do their reading.

So yes — **the PR exists to allow review.** More precisely: the PR is the place where the *substitute* for a human reviewer runs. Direct-to-`main` skipped that substitute entirely. Two halves run on a PR:

- The **mechanical half** (CI Gate) is **automatic and unskippable** — except by a deliberate admin override (see [The gate is self-discipline for the admin](#the-gate-is-self-discipline-for-the-admin)).
- The **AI-reviewer half** is **Codex**, the standard review, run from the development laptop with `scripts/request_codex_review.sh <PR#>` when the PR is ready — once, after the final push, because a review on its top model at reasoning `high` is slow and usage-capped. **CodeRabbit** and **Kody** review a PR only when asked; a read of the final head by either stands in when Codex has no verdict to give.

The discipline therefore has two parts: never bypass the mechanical gate, and **run the Codex review and read it**, with any review asked for, before merging. A review nobody reads reviewed nothing.

### Before vs. after

| | Old (direct) | New (PR-gated, since 2026-05-21) |
|---|---|---|
| Path to `main` | `git push` straight to `main` | branch → PR → checks + review → merge |
| Review | none | CI Gate (mechanical, automatic); an advisory AI review — Codex (the standard; `scripts/request_codex_review.sh`), with CodeRabbit and Kody on request |
| Speed | instant | minutes (wait for CI + reviewers) |
| Safety net | none | regressions caught before they reach `main` |
| Audit trail | commit message only | PR thread: diff, review comments, check history |

The trade is deliberate: a few minutes of latency per change buys a reviewer SKUEL otherwise lacks.

---

## The lifecycle of a change

1. **Branch off `main`.** `git checkout -b kind/short-description` (e.g. `docs/pr-workflow`, `fix/ownership-404`). `main` is protected — you cannot push to it directly.
2. **Commit and push the branch.** `git push -u origin <branch>`.
3. **Open the PR** against `main`: `gh pr create`. Write a real description — no reviewer writes into it (`.coderabbit.yaml` sets `high_level_summary: false`), so your description is the PR's only account of the change.
4. **CI starts on its own.** `ci.yml` runs path-guarded jobs (MyPy + unit tests when Python changed, a headless render smoke test when UI/static/Python changed, doc validation when docs/skills changed) and aggregates them into the **CI Gate** check. The **Codex Review Gate** (`codex-gate.yml`) also fires: for PRs touching `.py` files it is RED until `codex-considered` is applied — a considered review is mandatory on app-code PRs; for docs/tooling-only PRs it passes unless a Codex verdict comment is on the PR and not yet considered. **CodeRabbit** reviews nothing on its own: `.coderabbit.yaml` turns its automatic review off, so each push gets a skip notice and a skipped `CodeRabbit` check.
5. **Run the Codex review when the PR is ready.** For any PR touching Python files, run **`scripts/request_codex_review.sh <PR#>`** from the development laptop (from `app/`) — the Codex Review Gate is RED until a review is considered. It reviews the PR's head by number, whatever the laptop's checkout holds, so a PR a cloud session opened is reviewed the same way; **never post `@codex review`, or write the handle in a PR body or comment** — it requests no review (the hosted reviewer is switched off for this repo), and an `@` handle notifies whoever holds it. Do this once, after the final push, not on every intermediate commit: the script prints the account's 5-hour and weekly usage windows before it launches and after the run, and one review takes a large share of a window. **Wait in bounded foreground calls, and resume rather than start again:** a review at `high` can outlive a single tool call and runs detached, so it outlives the call that started it; on the development laptop (15 GB RAM, a 2 GB swapfile) Claude Code's low-memory guard stops *background* commands on transient desktop spikes. So run the script as a **foreground** call with a deadline under the harness's 10-minute tool cap (`scripts/request_codex_review.sh <PR#> 540`), and when it exits 3, **`scripts/request_codex_review.sh <PR#> 540 --resume`** as many times as needed. Every call waits on the same review for the PR's current head: `--resume` never starts one, and a plain run starts another only when the last attempt for that head left no verdict. When Codex has no verdict to give, see [When Codex has no verdict to give](#when-codex-has-no-verdict-to-give).
6. **Read the review of the final head, and answer it.** Codex's verdict is the comment the script posts; a CodeRabbit review asked for is its summary comment and, when it has findings, a review, and a summoned Kody's is its review or its check run ([how to read them](#who-reviews--and-which-one-is-the-gate)). Push fixes to the same branch, only for the findings that earn one ([When to stop](#when-to-stop-review-in-proportion-standing-2026-12-13)). CI re-runs, the label drops, and the Codex review is run again for the new head. Then post the [consideration note](#the-consideration-note) and apply the label with `scripts/apply_codex_considered.sh` (a clean Codex verdict is labeled by the review script).
7. **Run `./dev pre-merge <PR#>`** to confirm the PR is ready, against its current head: CI Gate green, Codex Review Gate green, a review of the head on the PR and the `codex-considered` label set (on a docs-only PR too), no CodeRabbit review of it still running inside its wait, and no Kody `CHANGES_REQUESTED`. Then: `gh pr merge <PR#> --squash --delete-branch`. (No `--admin` — that flag merges past unmet requirements; the admin bypass is reserved for genuine emergencies, per [The gate is self-discipline for the admin](#the-gate-is-self-discipline-for-the-admin).)

### Merge policy: gates green + a considered review means merge (standing, 2026-07-25)

An autonomous merge (including by an AI agent running the workflow) requires BOTH:

1. **CI Gate and Codex Review Gate green**, and
2. **a review of the final head — obtained, read, and considered.** On an ordinary PR
   that is Codex's verdict (`scripts/request_codex_review.sh`), with any review asked of
   CodeRabbit or Kody answered beside it in the consideration note. When Codex has no
   verdict to give, a review of the final head asked of CodeRabbit or Kody is the
   verdict. The label is the record of this on every
   PR, and `scripts/apply_codex_considered.sh` refuses to apply it to a head no reviewer
   has read. For docs/tooling-only PRs the gate **auto-passes with no verdict and no
   label**, so condition 2 does not come for free: run the Codex review explicitly
   before merging autonomously, and apply the label there too — `./dev pre-merge`
   (check 3) fails until some reviewer has read the head and the label is set.

No additional per-merge human sign-off is required or expected. Earlier ad-hoc practice
("wait for the founder's word at merge time") is superseded; the founder's controls are
the gates and this review-before-autonomous-merge requirement.

**One merge at a time on `main`.** Before merging, wait for `main`'s CI run on the merge
before it to end. `ci.yml` cancels a run still in progress on the same ref
(`concurrency: … cancel-in-progress: true`), so a merge made while that run is going cancels
it, and its integration tier never finishes on `main`. The next run does not make up for it
when its own change skips those jobs by path filter (a JS-only or docs-only merge).

### The consideration note

One PR comment, titled **"Review consideration"**, for the head that merges. It says
which reviewers read that head, and for each finding what was done: fixed (the commit),
or answered — accepted or rejected, and why. A finding is a hypothesis: measure it
against the code before either. A clean Codex verdict's comment carries its own
consideration line; the note is still owed when a reviewer asked for has findings, or
did not read the head (say which, and why the merge goes ahead without it).

### When to stop: review in proportion (standing, 2026-12-13)

A review loop does not end by itself. A reviewer finds something in every round, and each
fix is a push that needs a review of the new head. A fix that changes behaviour (an error
raised where one used to be swallowed) also brings its own rounds. One PR (#1818) ran 17
Codex rounds. Its goal held by round 4, and rounds 11–16 were mostly about error wording.
The stopping rule:

1. **Test the goal before the first review.** For a change to state or concurrency,
   write out every state × moment case and test each one, so the first round reads a
   finished change.
2. **Round 1 vs. Round 2 push boundary (refined 2027-01-01):**
   - **After Round 1:** one bundled push is allowed for security issues, regressions, and
     genuine defects in the lines this PR changed. No trickle pushes.
   - **After Round 2 (hard stop):** push **only** for a security issue, data loss, or a
     clear user-facing regression. Everything else — wording, pre-existing bugs, minor
     edge cases, extra hardening, or style polish — stops here and merges on the
     considered verdict.
3. **Don't push after the last review except under (2).** Every push needs another review,
   so a fix that does not qualify starts the loop again.
4. **End the loop on a round that is all wording, or only repeats findings already
   answered.** Merge on the considered verdict.
5. **Audit trail vs. backlog, and merge-report transparency.** Every finding on the
   merging head is answered in the [consideration note](#the-consideration-note) (the PR
   audit trail). Deferred findings are filed in the backlog only when they clear the
   filing bar (user-reachable defect, data loss, security hole, or CI/dev reliability);
   everything below the bar stays in the PR comment only. Report how significant the
   findings were rather than how many were fixed, and when anything was deferred end the
   merge report with two short bullets — **Filed in to-do:** and **Deferred, not filed
   (PR comment only):** (one line each + why) — so the founder has a quick sanity check
   without opening closed PR threads.

The gates do not change: the label still needs a review of the final head, and there is
still no `--admin` and no hand-applied label.

### CodeRabbit cannot hold a merge

CodeRabbit reviews a PR when asked: post its command as a comment of its own —
`@coderabbitai full review`, or `@coderabbitai review` (the commits since its last
review). With Kody's `@kody start-review`, that is the one place a reviewer's handle is
written in a PR. A review asked for covers the head it was asked on; after a later push,
ask again.

A rate-limited, paused or failed service must not deadlock a merge. `./dev pre-merge`
(check 4) waits on a CodeRabbit review of the head that is still running, or not yet
started, only until **thirty minutes after the PR took the head** — counted from the
push that gave the PR this head (GitHub's activity log; a retry of the review does not
move it; while the log does not hold the push, the head's first check stands in), or
from the last time its base changed under it. Past that, and for a review that ended
without reading the head (skipped, rate limited), it warns, and the merge stands on the
review that did read the head. A review asked for later than that is not waited on by
the check: whoever asked for it waits for it.

### When Codex has no verdict to give

A usage limit, a workspace out of credits, or a sign-in the CLI refuses ends the review
script with exit 1 and the CLI's own lines ("no verdict for `<head>`: codex exited …").
Exit 1 has other causes, and they are not this case: a verdict the secret scan withheld,
a comment that failed to post, a label that failed to apply. Those reviews produced a
verdict — recover it (the output names the stage and what to re-run) and consider it.
When the CLI itself gave no verdict, in order:

1. **The home that is signed in, when the refusal was the sign-in.** Run it again with
   `CODEX_HOME=<the home that is signed in>` before the command (and before every
   `--resume`); `ls -d ~/.codex*` lists the homes. Codex at `high` reads deeper than either
   reviewer asked for in its place, so it is worth the second run. When the signed-in account
   has no room (the script prints its usage windows), go straight to 2.
2. **Ask CodeRabbit or Kody for a review of the final head; its read is the verdict.**
   Post `@coderabbitai full review` or `@kody start-review` as a comment of its own; when
   CodeRabbit answers the request with a skip notice and no review, ask Kody. Carry on
   without waiting for the founder: read the review, answer it in the consideration
   note — which says that Codex refused and which reviewer read the head — and apply the
   label with `scripts/apply_codex_considered.sh`, which checks that read for itself.
   The author's own verification of the change does not shrink because the reviewer
   changed.
3. **No reviewer has read the final head: stop and tell the founder.** Each one asked
   was rate-limited, paused, refused or failed, or had not read the head thirty minutes
   after it was asked. Never `--admin`, never a hand-applied label, and `@codex review`
   is never the fallback.

**Stacked-PR caveat:** merging a base PR with `--delete-branch` auto-**closes** any open PR
stacked on that branch — GitHub does not retarget it, and a closed PR cannot be reopened after
its head was force-pushed (observed on #806, which required successor #807). Rebase the child
onto `main` and retarget it **before** deleting the base branch, or merge without
`--delete-branch` and delete the branch after the child is safe.

---

## Who reviews — and which one is the gate

Codex reads every PR, and CodeRabbit and Kody read one when asked; **two required status checks** gate it (CI Gate + Codex Review Gate). No reviewer is itself a gate, and they do **not** carry equal weight — conflating them is the most common point of confusion.

| Participant | What it checks | Posts | Trigger | Blocks merge? |
|---|---|---|---|---|
| **CI Gate** (`ci.yml`) | Mechanical invariants: 0 MyPy errors, valid doc cross-references | A required status check | **Automatic** — every PR/push | **Yes** — required check |
| **Codex Review Gate** (`codex-gate.yml`) | That an AI review of the head was **considered** — not any reviewer's verdict. The name, like the `codex-considered` label, is historical: whichever reviewer read the head | A required status check | **Automatic** — two tiers: (1) **Python files changed** → RED until `codex-considered` label applied; (2) **docs/tooling only** → RED only while a Codex verdict comment is on the PR and not yet considered; passes automatically with none | **Yes** — required check; cleared by applying the `codex-considered` label (auto-dropped on every new commit, so changed code is re-considered) |
| **Codex** — the standard review (the Codex CLI on the laptop, under the account signed in at `CODEX_HOME`, default `~/.codex`; its top model at reasoning `high`) | Full-spectrum review against `AGENTS.md` invariants | **One PR comment per reviewed head — never itself a status check** | **On demand** — `scripts/request_codex_review.sh <PR#>`, after the final push | **No** — advisory; the *gate* enforces only that a review was considered |
| **CodeRabbit** — on request (`coderabbitai[bot]`, configured by `.coderabbit.yaml`) | Full-spectrum review at its `assertive` profile, with `AGENTS.md` and `app/CLAUDE.md` as guidelines, plus the linters CI does not run (workflow, secret, Docker and infrastructure scanners) | One summary comment, edited in place; a review ("Actionable comments") or inline comments when it has findings; a check run named `CodeRabbit` (`skipped` on a push nobody asked it to review) | **On request** — a comment that is only `@coderabbitai full review` (or `@coderabbitai review`); about nine minutes. Its automatic review is off in `.coderabbit.yaml` | **No** — advisory, and its check is not required. It never approves or requests changes |
| **Kody** — on request (`kody-ai[bot]`, Kodus) | Semantic risks CI cannot prove — the v2 categories bug, security, performance and business logic at `high` severity and above, plus the dashboard Kody Rules — per `kodus-config.yml` (honoured only while the repo's `kodusConfigFileOverridesWebPreferences` is ON in app.kodus.io) | A check-run always; a real PR review **only when it has findings** — a clean run posts no review object, so its check-run concluding `success` on the head is its verdict | **On request** — `@kody start-review` | **Yes, when summoned** — `CHANGES_REQUESTED` holds the merge until resolved/dismissed |

> ℹ️ **What runs by itself.** CI. The Codex review is the laptop's CLI run; the hosted Codex reviewer (`chatgpt-codex-connector[bot]`) is switched off for this repo (2026-12-08) and posts nothing; CodeRabbit's automatic review is off in `.coderabbit.yaml`, and Kody's via its app.kodus.io toggle. **CI Gate is the only dependable automatic *gate***: CodeRabbit's check goes green when a review ends, whatever it found. Details: [`.github/workflows/README.md`](../../../.github/workflows/README.md).

**The trust model:**
- **CI Gate is the floor.** It is binary and mechanical. If it's red, something is objectively broken. It runs without being asked on every PR/push. (The **Codex Review Gate** also runs automatically but blocks on *process*, not findings — on a Python PR it is red until a review is marked considered; on a docs/tooling PR only while a posted review is unconsidered.)
- **Codex is the review the laptop runs.** `scripts/request_codex_review.sh <PR#>` reviews the PR's head and posts the verdict as **one comment** whose first line is the marker `<!-- codex-cli-review head=<sha> base=<branch> merge-base=<sha> model=… effort=… … digest=… -->` (withheld if the repository's secret scan reports it). The reviewer reads a worktree of a private repository holding only what the PR's head and base reach — no git hook or user git configuration acts on its checkout, the repository's git config and other objects are never readable — without the user's CLI configuration, with the account's connected apps off. Its *verdict* is *advisory* and **invisible to `gh pr checks`** — what shows up in checks is the separate **Codex Review Gate** (above), which only enforces that a review was *considered*. Read the verdicts on a PR:

  ```bash
  gh pr view <PR#> --json comments \
    -q '.comments[] | select(.body|contains("<!-- codex-cli-review ")) | "\(.createdAt)\n\(.body)\n"'
  ```

  **Five failure modes to rule out before you apply `codex-considered`:**
  1. **No verdict is not a clean verdict.** The script reads the verdict from the CLI's own session record — never from its prose — and exits 1, naming the field or record it could not find, whenever that record is missing or has an unexpected shape. Exit 1 is every other ending too — a verdict the secret scan withheld, a comment that could not be posted, a label that could not be applied — so read which one the output names: a verdict that was produced is recovered and considered, never replaced. Only when Codex gave no verdict for the head is the gate cleared on another reviewer's read of that head ([When Codex has no verdict to give](#when-codex-has-no-verdict-to-give)), and never on the assumption "no news is good news".
  2. **A verdict is for one diff: a head from a merge base on a base branch.** The marker names all three; a push makes it stale and so does a retarget (the gate drops the label on both), and a PR retargeted to another base, or whose base branch was rewritten under its name, is reviewed again. Run the script again for the new head. A finding's **premise** may already be gone from the code — `grep` for what it cites; a refuted finding is answered in a PR comment, then labeled.
  3. **The label can be race-stripped by an in-flight gate run.** The gate removes `codex-considered` when it processes a `synchronize` event (or a change of base) — and a gate run still **queued from the last push** does that *after* you apply the label. Apply it with **`scripts/apply_codex_considered.sh <PR#> 600 <reviewed-head> <reviewed-base>`** (the review script prints it filled in, and labels a clean verdict through it). It refuses any other head or base and any head no reviewer has read (a Codex verdict counts only from the repository's owner, a member or a collaborator, and only for the merge base the PR has now), waits for in-flight gate runs on the head SHA to finish, reads the PR once more (head, base and merge base), applies the label, and polls until the gate status actually reports green with the label on the PR (re-adding once if stripped). When the PR had moved as the label was written, it removes the label it wrote. A hand-applied label skips all of that.
  4. **A finding is a hypothesis, not a fact.** Measure it before acting on it, and never close one on the strength of a reviewer saying it was handled — the reviewer reads and reports; it changes nothing.
  5. **The script's exit code IS the verdict, and a pipe throws it away.** `request_codex_review.sh` exits **0** clean (posted and labeled) / **1** anything else — no verdict, a CLI refusal (its own lines are printed, and the script launches nothing until a later run has seen it reported), or a label that could not be applied after a clean verdict was posted (then only `apply_codex_considered.sh` needs re-running) / **2** findings (posted) / **3** still running, nothing posted (keep waiting with `--resume` — see step 5). Only **0** means both halves happened, so no code substitutes for reading the output. `script 2>&1 | tail -40; echo "EXIT=$?"` reports **`tail`'s** status, not the script's, so a findings run (exit 2) surfaces as `exit code 0`. The same shape launders a command that never ran: `127` becomes `0`, and empty output plus a zero code reads exactly like a clean review. Run it bare, or redirect and record the code inside the log — `cmd > "$LOG" 2>&1; echo "REAL_EXIT=$?" >> "$LOG"` — never into a compound whose own status is what gets reported.
- **CodeRabbit is a review on request.** Asked, it reads the PR and keeps **one summary comment**, edited in place, plus a review or inline comments when it has findings. Read what it holds for a PR, and whether it has read a head:

  ```bash
  gh api --paginate repos/linguistic76/skuel/issues/<PR#>/comments \
    -q '.[] | select(.user.login == "coderabbitai[bot]") | .body'
  gh api --paginate repos/linguistic76/skuel/pulls/<PR#>/reviews \
    -q '.[] | select(.user.login == "coderabbitai[bot]") | "\(.commit_id[0:8]) \(.state)\n\(.body)\n"'
  # Its findings are the inline comments: neither read above returns their text.
  gh api --paginate repos/linguistic76/skuel/pulls/<PR#>/comments \
    -q '.[] | select(.user.login == "coderabbitai[bot]") | "\(.commit_id[0:8]) \(.path):\(.line // .original_line)\n\(.body)\n"'
  scripts/review_evidence.sh <PR#> <head-sha> <base>     # codex / coderabbit / kody: read, running or none
  ```

  **Five things to know before you count it as a read:**
  1. **Its check's colour is not its verdict.** The check run named `CodeRabbit` reports that a review ended. It is green with a finding open; a skipped or paused review ends it `skipped`, a rate-limited or failed one `neutral`. Only its comments say what it found.
  2. **The summary comment names the head it covered** — "up to `<sha5>`" in its text. Its status line reads "No actionable comments were generated in the recent review." when it found nothing. A review object is for the push it was made on: after a later push its `commit_id` is an older head, while the summary may say its findings "still apply to this revision" — read both.
  3. **`review_evidence.sh` counts it as a read only on two facts together, both about this PR:** its latest check run for the PR on that head (the one named `CodeRabbit`) concluded `success`, having started since the PR had the diff it has now — since it took the head, was last retargeted, and a push to its base last moved the merge base (its marker names no base: after any of those, ask it for a full review); and its summary comment, by the bot's own account, was updated since that run started and names the head as the commit it assessed. The marker it reads (`change_assessment_commit:"<sha>"`, in the comment's hidden lines) is not documented by CodeRabbit, so the script reads it strictly: when CodeRabbit changes its comment, the script answers `none`, the applier refuses, and the fix is to the script — never a hand-applied label.
  4. **Which configuration a review used is in its "Recent review info"** (the summary comment): the file, branch and commit. `.coderabbit.yaml` is read from the PR's own branch, so a change to it is in force on the PR that makes it.
  5. **It reads less deeply than Codex at `high`.** Standing in for Codex, it does not shrink the author's own verification of the change.
- **Kody is a review on request.** It reviews only on **`@kody start-review`**. *When* it runs, its `CHANGES_REQUESTED` review (configured via `isRequestChangesActive: true`) holds the merge, and its check-run concluding `success` on the head is its clean verdict.

Why one standard review, and two on request? Codex reads deep, once, when asked (a slow, usage-capped review of the final head), and every PR gets it. CodeRabbit and Kody are independent models, asked for when a second read is wanted or when Codex cannot give one. None can deadlock a merge — a flaky, usage-capped external service never should — because the only *automatic gates* are the mechanical CI Gate and the label, and the label needs one reviewer's read of the head. The cost of that choice is honest: the gate checks that a review was considered, not that it was understood. That part is the author's.

---

## What the gate enforces — and what it doesn't

### The gate is self-discipline for the admin

Branch protection on `main` is: **require a PR + a green CI Gate, 0 human approvals required, `enforce_admins=false`.** That last setting means the **admin (the founder) can bypass the gate** — merge despite a red check, or push directly in an emergency.

This is intentional for a solo project (no second person exists to unblock you), but be honest about what it means: **for the admin, the gate is advisory; its value depends on choosing to honor it.** For everything that runs *as* automation (CI, agents, bots), the gate is binding. The discipline the workflow buys is only as real as the founder's willingness to wait for green.

### Drafts and on-demand review

- Open a PR as a **draft** to iterate before inviting review; mark it *ready for review* when it's done. CI still runs on a draft.
- Every review is **on demand**: run `scripts/request_codex_review.sh <PR#>` after the final push, and again after any later one. A CodeRabbit or Kody review is asked for by its command, and is asked again after a later push.

### Never commit directly to `main`

All work goes through a branch + PR — no exceptions except a genuine production emergency. Direct pushes to `main` skip every gate and every reviewer (CI, Codex, CodeRabbit) and leave no review audit trail. The `enforce_admins=false` setting makes direct pushes technically possible for the admin, but they are not part of the normal workflow.

### The decommission check (consumer-death rule)

When a PR **deletes or reroutes a consumer** — removes a service, swaps a call site to a new mechanism, deletes an adapter — name in the PR description what upstream machinery just lost its **last invoker**. What happens to that machinery follows the existing staged-vs-abandoned line (CLAUDE.md § One Path Forward): if it is genuinely staged work with a concrete integration intent, register it deliberately (a `PLANNED_*` tier in `scripts/detect_bloat.py`, or a debt-register row with a trigger); otherwise **delete it in the same PR** — a PLANNED entry is a completion backlog, not an escape hatch for abandoned paths. Silence is the failure mode: the orphan stays wired and later reads as alive.

Corollary for liveness audits: **construction is not liveness.** A class built in the composition root, injected on every boot, and annotated "REQUIRED" can still have zero production invocations — audit *invocation reachability from production entry points* (routes, background workers, event subscriptions, one-shot `./dev` scripts), never construction alone. Both failure modes shipped together in the `query_builders/` stack: it lost its last invoker as a side effect of feature PRs (2026-02-09, 2026-05-12) with no decommission step, and a deliberate audit then certified the corpse as live because it was constructed at boot (#58/#66; corrected 2026-08-16). No gate can catch this mechanically — invocation reachability is flow analysis, which SKUEL's linters deliberately refuse — so, like the rest of this section, it is self-discipline.

### Closing orphaned PRs after a cherry-pick

When commits are cherry-picked to `main` directly (e.g. because the branch diverged after a prior session landed commits on `main`), the PR remains open on GitHub with `mergedAt: null` — a confusing audit trail. After cherry-picking, **close the PR with a note** citing the SHAs that landed:

```bash
gh pr close <PR#> --comment "Work landed via cherry-pick: <sha1>, <sha2>, <sha3>. Branch had conflicts due to prior direct commits on main."
```

This closes the record cleanly so the PR history accurately reflects what shipped.

---

## Observations & possible improvements

*Noticed while documenting the setup (2026-05-22). None are blocking; listed for a future pass.*

1. ~~**No PR template.**~~ *(Resolved 2026-05-22)* — `.github/pull_request_template.md` now exists, so descriptions are standardized — valuable because the human description is the PR record (no reviewer writes a summary into it).
2. ~~**`develop` branch is referenced but doesn't exist.**~~ *(Resolved 2026-05-22)* — `develop` was dead config in `ci.yml` and `kodus-config.yml`; removed, since only `main` exists. Re-add it to both if a staging flow is ever introduced.
3. ~~**`codex-review.yml` uses `pull_request`, not `pull_request_target`.**~~ *(Resolved)* — the comment-bot workflow is retired; the Codex review runs from the laptop's script.
4. **No reviewer's verdict is visible to `gh pr checks`.** By design — Codex's *review* is a comment, and CodeRabbit's check reports only that a review ended (the **Codex Review Gate** is a check, but it tracks whether a review was *considered*, not what it said). So "merge when checks pass" can clear the gate without anyone reading a verdict. Reading the reviews before applying `codex-considered` is part of the merge ritual (a clean Codex verdict's comment carries the consideration line).

---

## See also

- [Working Through an Arc](ARC_WORKFLOW.md) — a run of PRs toward one goal: the ledger, a kickoff per PR, orchestrator mode, and what happens to a find a PR does not fix
- [`.github/workflows/README.md`](../../../.github/workflows/README.md) — operational reference: who runs on a PR, `ci.yml` job graph, branch-protection `gh` command, dashboard-only steps
- [`AGENTS.md`](../../../AGENTS.md) — the invariants Codex (and other agents) review against
- [GitHub Fundamentals](../guides/GITHUB_FUNDAMENTALS.md) — local → remote git/GitHub workflow basics
- [Git Hooks](GIT_HOOKS.md) — local automation that runs outside CI
