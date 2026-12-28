---
name: docs-skills-evolution
description: >-
  Guide for evolving SKUEL's documentation and skills in rhythm with library
  upgrades and internal refactors. Use when updating docs or skills after a
  dependency upgrade, auditing doc staleness, writing ADRs, or maintaining
  cross-references.
---

# Documentation & Skills Evolution

**Expert guide for how SKUEL's documentation and skills evolve in rhythm with the ecosystem.**

## Core Philosophy: Alignment with Ecosystem

**SKUEL doesn't dictate evolution - it responds to and aligns with the evolution of its tech stack.**

### The Fundamental Principle

SKUEL is built on established open-source technologies:
- **FastHTML** - Server-rendered hypermedia framework
- **Neo4j** - Graph database
- **Pydantic** - Data validation
- **Alpine.js** - Client-side reactivity
- **Prometheus** - Metrics collection

**When these libraries evolve, SKUEL adapts.** We don't maintain backward compatibility or create legacy wrappers. We follow the "One Path Forward" philosophy.

### What This Means

| Scenario | SKUEL Response |
|----------|----------------|
| **Library upgrades to new major version** | Update all code to use new API (no wrappers) |
| **Library deprecates a feature** | Remove usage immediately, adopt replacement |
| **Library introduces better pattern** | Evaluate and adopt if superior |
| **Library changes philosophy** | Align with new direction or re-evaluate dependency |

### Historical Context Preservation

When patterns change, **we delete the old code but preserve the context**:

```markdown
## ADR-XXX: Migrated from Pattern A to Pattern B

**Context:**
FastHTML 1.4 introduced automatic form validation (PEP 695 type hints),
deprecating manual validation decorators.

**Decision:**
Remove all @validate decorators, adopt native FastHTML validation.

**Historical Note:**
Prior to FastHTML 1.4, we used manual @validate decorators (see commit abc123).
This pattern was necessary because FastHTML lacked native validation.
When FastHTML added this feature, we immediately migrated to align with
the framework's intended usage.
```

**Key**: ADRs show *why* we changed (external forces), not just *what* changed.

**History lives in the record, never in the code.** A comment or docstring states what
the code does now, in the present tense — no PR numbers, dates or "used to". The commit
message holds what changed; the ADR or `done/` doc holds why; code may point at the
record, never retell it. See `/docs/patterns/DOCSTRING_STANDARDS.md` § Anti-Pattern 4;
`./dev history-in-code` is the advisory census of what is left to sweep.

---

## Two Drivers of Doc Evolution

Doc evolution has two equally important triggers:

| Driver | Frequency | Workflow |
|--------|-----------|----------|
| **Library upgrade** | Major versions, deprecations | Part 1 (Library Upgrade) |
| **Internal refactor** | Decompositions, renames, merges | Part 2b (Stale Document Audit) |

**Documentation changes more frequently (70% of evolution):**
- Code patterns evolve → docs updated
- Bug fixes reveal edge cases → docs clarified
- Library minor versions → syntax examples updated
- Performance optimizations → pattern docs evolved
- Internal refactors drift from existing docs → staleness audit

**Skills change less frequently (30% of evolution):**
- Library major version changes core API
- Fundamental pattern shifts across many files
- New cross-cutting concerns emerge
- Internal refactors change file layouts referenced in skills

**Post-commit docs check** (`scripts/post_commit_docs_check.py`, wired via `../.agents/hooks.json`, `.claude/hooks/post-commit-docs.sh`, and `./dev docs-check`) detects changed files and prompts doc/skill review. Cross-reference validation (`validate_cross_references.py`, `./dev health-xref`) runs in `./dev health` and the weekly janitor; it also lists **stale skills** — those whose `primary_docs` have a commit after the skill's `last_reviewed` (see reference.md § Skill Staleness).

---

## Detailed Workflows

For the full step-by-step workflows — library upgrades, pattern deprecation, stale-document audits, new-feature documentation, the cross-reference system, validation & tooling, the validation checklist, ADR creation, and the fundamentals-vs-adaptive decision framework (Parts 1–8) — see **[reference.md](reference.md)**.

---

## Quick Reference

### File Locations

| Purpose | Location |
|---------|----------|
| Health check scripts | `scripts/health/` — see `docs/tools/HEALTH_CHECKS.md` for the roster (a list here goes stale the moment a check is added) |
| Health check docs | `docs/tools/HEALTH_CHECKS.md` |
| Skills metadata | `.claude/skills/skills_metadata.yaml` |
| Post-commit doc check | `scripts/post_commit_docs_check.py` (wired via `../.agents/hooks.json`, `.claude/hooks/post-commit-docs.sh`, `./dev docs-check`) |
| Post-merge hook | `scripts/git-hooks/post-merge` |
| Cross-reference validator | `scripts/validate_cross_references.py` |
| Library change detector | `scripts/detect_library_changes.py` |
| Cross-reference index | `docs/CROSS_REFERENCE_INDEX.md` (auto-generated) |
| ADR template | `docs/decisions/ADR-TEMPLATE.md` |

### Key Commands

```bash
# Health checks (run after any refactor/rename)
./dev health              # the whole set
./dev help                # the individual health-* targets, always current
./dev health-names --list # print full RENAMED/DELETED tables
# Roster and what each check finds: docs/tools/HEALTH_CHECKS.md
# (a member list here is a catalog copy that goes stale the moment a check is added
#  — this one silently was, across two additions, before anyone noticed)

# Cross-reference validation
uv run python scripts/validate_cross_references.py
uv run python scripts/validate_cross_references.py --verbose

# Detect library changes
uv run python scripts/detect_library_changes.py

# Regenerate cross-reference index
uv run python scripts/generate_cross_reference_index.py
```

### Evolution Philosophy Summary

1. **SKUEL aligns with ecosystem** - Library evolution drives SKUEL evolution
2. **One path forward** - No backward compatibility, no legacy wrappers
3. **Preserve context** - ADRs show *why* we changed (external forces)
4. **Documentation focus** - 70% docs evolve, 30% skills evolve
5. **Validate early** - Post-commit detects new docs; post-merge detects library changes; `./dev health-xref` finds broken links and stale skills
6. **Fundamentals vs adaptive** - Respect library patterns, adapt SKUEL patterns

---

## Related Documentation

### Core Philosophy
- `/docs/patterns/DOCSTRING_STANDARDS.md` - Three-layer documentation approach
- `/docs/decisions/ADR-TEMPLATE.md` - How to document decisions
- `/CLAUDE.md` - "One Path Forward" philosophy

### Cross-Reference System
- `/docs/CROSS_REFERENCE_INDEX.md` - Auto-generated skill↔doc mapping
- `.claude/skills/skills_metadata.yaml` - Central registry

### Health Check Tooling
- `/docs/tools/HEALTH_CHECKS.md` - The health-check roster and what each check finds
- `scripts/health/stale_names.py` - Maintainable RENAMED/DELETED tables (update on every rename)

---

**Last Updated:** 2026-09-29
