<!--
Two AI reviewers read this PR, both advisory. Codex (required on Python PRs) is run
from the development laptop with `app/scripts/request_codex_review.sh <PR#>`, after
the final push. CodeRabbit reviews every push on its own and is the fallback when
Codex has no verdict to give. The hosted Codex reviewer is switched off for this
repo: never write its handle in a PR body or comment (it requests nothing). No
reviewer writes a summary into this description, so it is the PR's only account
of the change — write a real one. See app/docs/development/PR_WORKFLOW.md for who
reviews this PR and which checks gate the merge.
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
Anything the reviewers should focus on. CI Gate and the Codex Review Gate are the
required checks: the second is green once a review of the head was considered (a
"Review consideration" comment answers each finding, then the label). Invariants
are in /AGENTS.md. One Path Forward: no back-compat shims — the old path should be
deleted, not preserved.
-->
