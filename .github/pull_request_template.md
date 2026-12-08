<!--
No AI reviewer runs automatically — the Codex review (advisory, required on Python
PRs) is run from the development laptop with `app/scripts/request_codex_review.sh
<PR#>`; comment `@kody start-review` for Kody's gating review. The hosted Codex
reviewer is switched off for this repo: never write its handle in a PR body or
comment (it requests nothing). Kody generates no PR summary, so this
description is the PR's only account of the change — write a real one. See
app/docs/development/PR_WORKFLOW.md for who reviews this PR and which checks gate
the merge.
-->

## What & why

<!-- What does this change do, and why does it need to exist? -->

## Type of change

- [ ] Feature
- [ ] Fix
- [ ] Refactor (no behavior change)
- [ ] Docs / skills
- [ ] CI / tooling

## How it was verified

- [ ] `./dev quality` passes (ruff + SKUEL linter + cypher checks + 0 MyPy errors)
- [ ] Tests added/updated where behavior changed
<!-- Note anything you ran manually (e.g. launched the app, hit the route). -->

## Reviewer notes

<!--
Anything the reviewers should focus on. CI Gate is the required check (automatic).
AI reviewers are on demand: `@kody start-review` gates (CHANGES_REQUESTED holds the
merge); the Codex review (`app/scripts/request_codex_review.sh`) is advisory (one
comment per reviewed head — not a status check). Invariants
are in /AGENTS.md. One Path Forward: no back-compat shims — the old path should be
deleted, not preserved.
-->
