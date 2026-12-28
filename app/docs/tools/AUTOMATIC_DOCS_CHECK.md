---
updated: 2026-12-28
---

# Automatic Documentation Check
**Status:** Active (shared analyzer + Antigravity and Claude Code hooks)
**Date Added:** 2026-01-30
**Replaced:** 2026-03-30 (migrated from the former `docs_contextual_check.py` / `docs_contextual_check_v2.py` scripts + git post-commit hook to assistant hooks)

## Overview

When an assistant makes a git commit, SKUEL checks whether documentation needs updating. A shared analyzer (`scripts/post_commit_docs_check.py`) collects changed code files, finds referencing docs and skills (including `CLAUDE.md` and `GEMINI.md`), and cross-references `skills_metadata.yaml`. Three doors call the same analyzer:

- **Claude Code** — a `PostToolUse` hook on Bash (`.claude/hooks/post-commit-docs.sh`). It adds the advisory to the model's context (`hookSpecificOutput.additionalContext`) and shows the user a one-line `systemMessage`.
- **Antigravity** — two hooks (`../../../.agents/hooks.json`). `PostToolUse` on `run_command` cannot add context, so it writes the advisory to `skuel-docs-check-pending` in the worktree's git directory, and `PreInvocation` hands it over before the next model call.
- **Direct CLI** (`./dev docs-check [REV]`) — runs the analyzer on `HEAD` or any revision, as often as it is asked.

## How It Works

### Which commit a hook reports

A hook runs after every command an assistant runs. When the command mentions a commit, the script asks git for the newest one made in this worktree:

```bash
git rev-list --walk-reflogs --max-count=1 --since='30 minutes ago' --grep-reflog='^commit' HEAD
```

HEAD's reflog is git's own record of it: `git commit` writes one `commit` entry there for each commit it makes, however the command was written and whatever ran after it. Nothing here works out the commit from the command line.

- **This worktree only.** Each worktree has its own HEAD reflog, so a commit made in another worktree or repository is not reported here. A checkout, a merge and a pull write other kinds of entry.
- **Once.** The sha is kept in `skuel-docs-check-last` in the worktree's git directory, which both assistants read, so each commit is reported at most once. A commit that flagged nothing counts as reported.
- **Half an hour.** An older commit is not offered. The window leaves room for a commit at the head of a long command chain (`git commit ... && ./dev quality`).
- **Not one made by hand.** Only the command counts, not its output (`git status` prints "nothing to commit") or your message. So a commit you make yourself is not put to an assistant that is busy with something else. If one of its commands does mention a commit within the half hour, it gets one advisory for a real, recent commit.

`gh pr merge` makes its commit on the server, so it is never reported. That is by design: branch content is checked at local commit time.

### What it reports

1. Collects changed code files (`.py`/`.js`/`.css`/`.sh`/`.toml`/`.yaml`, deletions included) from the commit
2. Finds docs/skills that reference those filenames, in the files checked out when it runs
3. Cross-references `skills_metadata.yaml` to identify affected skills

```
POST-COMMIT DOCS CHECK: A commit just landed...

Changed code files (3):
  - core/services/tasks_service.py
  - core/services/tasks/tasks_core_service.py
  - adapters/inbound/tasks_routes.py

Docs that reference changed files (2):
  - docs/patterns/SERVICE_CONSOLIDATION_PATTERNS.md
  - .claude/skills/python/SKILL.md

Skills that may need review (1):
  - @python (skill file directly references changed files)

ACTION: ...determine if any of the flagged docs are actually stale...
```

The assistant then reads the flagged docs, compares them against what actually changed, and either updates stale content or confirms nothing needs changing.

### Staleness Decision Policy — Present-Tense Docs vs Pinned Snapshots

When the hook flags a doc, classify it before deciding whether "references a
changed file" means "stale" (established on PR #577/#578, 2026-07-09):

- **Present-tense docs get currency fixes.** Architecture, patterns, guides,
  reference — and **roadmaps with open phases**: as long as any phase is
  unfinished, a roadmap is read for current understanding, so a claim that now
  reads as a wrong *present* fact must be corrected. Where such a doc narrates
  history, keep the history accurate and add the present state (e.g. "X/Y *at
  convergence time*; the set is registry-sourced, Z joined later via arc #N")
  rather than rewriting what happened.
- **Pinned snapshots stay as written.** Docs that declare their own
  point-in-time scope — reviews pinned to a reviewed commit
  (`docs/Reviews/*` with a `**Reviewed commit:**` header), dated outcome
  logs, ADR *Context* sections describing the world at decision time. Their
  line numbers, counts, and vocabulary are correct *relative to the pinned
  revision*; "updating" them makes the doc claim it reviewed code it didn't.

The test: does the doc **declare its own snapshot** (a reviewed commit, a
date-scoped outcome)? → pinned, leave alone. Is it **read to understand the
system today** (any doc with open or forward-looking content)? → present-tense,
fix currency.

If pinned snapshots accumulating drift becomes a problem, the lever is a
lifecycle convention (archive or prune resolved reviews), not in-place edits.

### What It Can Detect

- Cross-references: docs that mention changed code files
- Skill staleness: skills whose primary docs or skill files reference changed code
- Statistical updates: the assistant semantically evaluates whether counts/metrics are stale

### What It Can't Detect

- Conceptual changes: major architecture shifts requiring manual review
- New features: entirely new functionality not yet documented
- Docs that describe a changed file without naming it (prose-only references)

### When It's Silent

- No code files (`.py`/`.js`/`.css`/`.sh`/`.toml`/`.yaml`) in the commit
- No docs reference the changed filenames
- No commit was made in this worktree in the last half hour, a failed `git commit` included
- The commit was already reported (`skuel-docs-check-last`)
- The commit was made outside an assistant (standard git commits bypass the hooks)

---

## Architecture

### File Locations

| File | Purpose |
|------|---------|
| `scripts/post_commit_docs_check.py` | Shared commit analyzer, `./dev docs-check` CLI, and hook formatters |
| `../../../.agents/hooks.json` | Antigravity `PostToolUse` + `PreInvocation` hook wiring |
| `.claude/hooks/post-commit-docs.sh` | Claude Code `PostToolUse` hook, wired in `.claude/settings.json` |
| `.claude/skills/skills_metadata.yaml` | Skill registry (source of truth for skill metadata) |
| `scripts/docs_freshness.py` | Traditional mtime-based staleness checker |
| `scripts/docs_update.py` | LLM-assisted doc updater |

### Detection Flow

```
An assistant runs a command that mentions a commit
    |
Its hook starts post_commit_docs_check.py --hook claude|antigravity
    |-- 1. Ask git for the newest commit made here; stop if there is none, or it was reported
    |-- 2. Collect the changed code files
    |-- 3. Search docs/skills for references to those files
    |-- 4. Cross-reference skills_metadata.yaml
    |
Advisory added to the assistant's context
    |
The assistant evaluates semantic staleness
    |-- Updates stale docs
    |-- Or confirms nothing needs changing
```

---

## Comparison with docs_freshness.py

| Feature | Post-commit hook | docs_freshness.py |
|---------|-----------------|-------------------|
| **Trigger** | After an assistant's git commits | Manual/scheduled |
| **Detection** | Git-aware + semantic eval | Mtime + file refs |
| **Speed** | ~80ms | Instant |
| **Cost** | $0 (uses the active session) | Free |
| **Accuracy** | ~80% coverage | ~20% coverage |
| **Use Case** | Real-time after changes | Scheduled audits |

**Recommendation:** Use both!
- Post-commit hook: after commits (real-time, semantic)
- `docs_freshness.py`: weekly/monthly audits (scheduled, mtime-based)

---

## Historical Note

Prior to 2026-03-30, documentation checking used two scripts:
- the former `docs_contextual_check.py` (v1) / `docs_contextual_check_v2.py` — standalone Python scripts that ran LLM analysis
- `scripts/hooks/post-commit` — a git hook that called the v2 script

These were replaced by the Claude Code PostToolUse hook, which is simpler (a shell script that injects context into the active Claude session) and costs $0 in additional API calls.

---

## Related Documentation

- `/docs/user-guides/documentation-freshness.md` - Complete freshness guide
- `/docs/development/GIT_HOOKS.md` - Git hooks overview
- `/scripts/docs_freshness.py` - Traditional mtime-based checker
- `/scripts/docs_update.py` - LLM-assisted doc updater
