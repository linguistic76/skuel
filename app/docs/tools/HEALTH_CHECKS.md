---
title: Codebase Health Checks
updated: 2026-12-20
status: current
category: tools
tags: [health, scripts, dead-code, documentation, maintenance, drift]
related: [AUTOMATIC_DOCS_CHECK.md, BLOAT_DETECTION.md]
---

# Codebase Health Checks

**Status:** ✅ Active
**Date Added:** 2026-03-03
**Location:** `scripts/health/`

## Overview

> Reading this as the founder rather than as an engineer? Start with
> [The Weekly Janitor](../user-guides/weekly-janitor.md) — where the Monday report lands, what red means, and
> the two-minute ritual.

Automated checks that prevent codebase drift — the kind that accumulates silently between refactors: orphaned files, broken doc links (line citations past the end of a file included), stale names in documentation examples, duplicated document sections, skill↔doc cross-reference inconsistencies, mypy suppressions that have stopped suppressing anything, a secret scan that has started firing on the repository's own content, and docs that describe routes the application does not register.

```bash
./dev health              # run every check except health-mypy
./dev health --list       # print the roster the janitor consumes (name:script)
./dev health-modules      # dead Python modules only
./dev health-links        # broken doc links only
./dev health-names        # stale identifiers in docs only
./dev health-headings     # repeated headings under one parent only
./dev health-updated      # docs whose `updated:` stamp has rotted or is missing
./dev health-xref         # cross-reference + staleness only
./dev health-secrets      # run the commit-time secret scan over the whole tracked corpus
./dev health-claims       # route claims in docs vs the runtime route table (advisory, exit 0)
./dev health-mypy         # dead mypy suppressions only (~80s — NOT in ./dev health)
```

The roster itself lives in ONE place — the `HEALTH_CHECKS` array in `app/dev` —
which the `health` block, the `health-<name>` dispatcher, this help text and
`.github/workflows/weekly-janitor.yml` (via `./dev health --list`) all read.
Adding a check is one edit there. The block above is the one surviving copy and
is pinned to that array by `tests/unit/scripts/test_health_check_parity.py`,
which *discovers* command blocks rather than naming files — a second copy
planted anywhere under `docs/` or `.claude/skills/` is covered on arrival.

Every check but `health-claims` (§ 9 — advisory by ruling, exit 0 always) exits
non-zero when issues are found, so they can be used in CI —
and all of them now ARE: everything in `./dev health` runs weekly via
`.github/workflows/weekly-janitor.yml` (Mondays 06:30 UTC, together with the
full bloat report), which maintains an always-open status issue and fails
its run on findings; `health-mypy` has its own weekly workflow
(`mypy-suppressions.yml`, Mondays 06:00 UTC). Both are advisory — neither
feeds the CI gate. The third Monday instrument beside them is not a health
check: `composed-test-run.yml` (05:00 UTC) runs the composed test session —
`./dev test --cov`, both tiers in one process, the shape the PR jobs never
run — and appends the coverage gap picture (`./dev coverage-summary`) to its
step summary; a red run opens a marker-keyed issue. Same advisory standing,
same reason for the clock; described in `TESTING.md` § Continuous Integration
and `.github/workflows/README.md` § Scheduled workflows.

> The per-check sections below are the inventory. This overview deliberately carries no
> count: the command block above is a *pinned* copy of the roster, and
> `duplicate_headings.py` exists precisely because an unpinned summary that restates a
> fact outlives the fact.

**`health-mypy` is deliberately outside `./dev health`.** The others are file scans that finish in seconds; the mypy audit needs one full type-check run per suppression it verifies. Bolting ~80s onto the aggregate target is how a health target stops being run at all — so it gets its own entry point and a weekly CI schedule instead.

---

## The Checks

### 1. `dead_modules.py` — Zero-Importer Python Files and Orphan Packages

Scans all production Python files and finds those that are never imported anywhere,
then scans every package for one nothing outside it imports.

```
Dead Module Detector
============================================================
Scanning 934 production Python files (758 subjects)...

Dead Modules — 23 files with zero importers:
These are not imported anywhere in production code.
Review before deleting — some may be loaded by convention.

  (example removed — skuel_query_templates.py deleted March 2026)
```

**What it scans:** All `.py` files outside `NEVER_SCAN_DIR_PARTS` (`tests/`, `.venv/`, `.claude/`, `examples/`, the caches — and `plans/`, the gitignored thinking surface: a prototype parked there is in no clone, so reading it would make the verdict machine-dependent).

**What counts as "imported":** Three patterns are detected:
| Pattern | Example |
|---------|---------|
| Direct import | `import core.services.tasks_service` |
| From-import | `from core.services.tasks_service import TasksService` |
| Package import | `from core.services import tasks_service` |

**What is excluded from the dead list (but still scanned for imports):**
- `__init__.py` files — re-exports count, but `__init__.py` itself isn't flagged
- `scripts/` directory — `scripts/dev/bootstrap.py` loads routes; those imports count
- Entry points: `main.py`, `services_bootstrap/compose.py`

#### The orphan-package pass

That third exclusion has a cost the module pass cannot see: an `__init__.py` is
not a subject but *is* an importer, so a self-contained package clears itself.
Its `__init__` imports its modules, so every module in it has an importer, and
the package reads as alive from the inside. `core/services/search` survived that
way for the repo's entire history — 357 lines, never imported by anything, and
only the one file its `__init__` forgot to re-export was ever flagged (#1086).

The second pass asks a different question: **does anything outside this
directory tree import it?** Three scoping rules, all deliberate:

- **Tests count as importers here** (unlike the module pass). A package whose
  only consumers are tests is exercised, not abandoned. Ignoring them condemns
  `agent/` (an ADR-075 entry point) and `core/models/vectors` (test-covered) —
  neither is dead, and deleting on that signal is the known bloat-scanner
  test-reference failure.
- **Packages holding no code are skipped** — a docstring-only namespace
  directory (`ui/curriculum`, `ui/study`). This is deliberately *not* "every
  `__init__`-only package": an `__init__.py` can be the implementation —
  `core/services/templates` defines all its service classes there, with no
  module beside it — and skipping those would make them permanently invisible.
  Re-export-only facades are checked too: a facade nothing imports is exactly
  what this pass is for.
- **Packages holding an entry-point, convention-loaded, or staged module are
  skipped**, mirroring the module pass — they are reached by execution or
  registration, never by import, so "nobody imports it" says nothing about
  them. Without this, `agent/` (the ADR-075 vault-agent CLI) passed only
  because tests happen to import it; deleting those tests would have reported
  a live CLI as orphaned and failed the weekly janitor.

Pinned by `tests/unit/scripts/test_dead_modules.py`.

**Output:** File path, line count, first comment/docstring as a hint.

**How imports are found:** `collect_imports` parses each file with `ast` and
reads `Import` / `ImportFrom` nodes. Multi-line parenthesized imports, `as`
aliases, and relative imports (`.foo`, `..bar`, resolved to absolute dotted
paths) all come out of the parser correctly — no pattern-matching involved.

**An import in prose is not a reference.** This is the point of parsing rather
than scanning text, and the reason it matters is subtle: the previous regex
matched `from x import y` anywhere in a file, *including inside the module's own
docstring*. A module whose USAGE block read `from core.utils.thing import helper`
therefore vouched for itself and could never be reported dead. Three modules hid
that way for months and were deleted in #1088.

A file that will not parse is **reported and fails the run** rather than skipped:
it contributes no imports, so anything only it imports would otherwise be
misreported as dead — a false positive is worse than a loud complaint.

**When a file is flagged:** Review before deleting. Ask:
1. Is it imported indirectly (dynamic loading, plugin system)?
2. Is it a convention-loaded file (e.g., a config that's imported by name at runtime)?
3. Is it actually dead and should be deleted?

---

### 2. `dead_doc_links.py` — Broken Documentation Links

Scans all `.md` files in `docs/` and `.claude/skills/` for broken path references.

```
Dead Doc Link Validator
============================================================
Scanning 435 Markdown files in docs/ and .claude/skills/...
6 file(s) carved out: freeform notes + templates (links unvalidatable by construction)
73 file(s) carved out: history directories (dated records, where a dead link is the record being faithful)
30 target(s) skipped: registered application routes (891 paths in the runtime route table)
0 target(s) skipped: <!-- historical --> markers
0 target(s) skipped: <!-- planned --> markers

Broken References — 497 dead links:

  docs/INDEX.md  [INDEX.md]
    L  14  [link]      docs/decisions/ADR-029-graphnative-service-removal.md

  docs/patterns/protocol_architecture.md
    L 500  [backtick]  /core/services/base_service.py
```

**Four reference kinds detected** (examples cite real files — the checker scans
this doc too, including these fenced samples, so a made-up example path would
self-report as broken):

| Kind | Example | Detection Method |
|------|---------|-----------------|
| `[link]` | `[text](../INDEX.md)` | Markdown link syntax |
| `[backtick]` | `` `core/services/base_service.py` `` | Inline code spans that look like paths |
| `[bare]` | `/docs/patterns/linter_rules.md` in prose | Bare absolute paths with project prefixes |
| `[code]` | `cp core/services/base_service.py …` inside a ` ``` ` block | Path-looking tokens in fenced code blocks |
| `[line]` | `` `core/services/base_service.py:12` ``, "line 12 of `base_service.py`" | Line citations: the file must exist AND have at least that many lines (see below) |

**Two citation forms, one per direction.** A link whose both ends are inside `docs/` is
written **relative to the citing file** (`../patterns/linter_rules.md`; a sibling is just
`linter_rules.md`) — the form Obsidian generates, and the only one its rename propagation
reaches, since `docs/` opens as a vault. Everything else is **repo-root-absolute** (starting
with `/`): a doc citing code (`/core/services/base_service.py`), a skill or CLAUDE.md citing
a doc. `scripts/docs_relative_links.py` (`./dev docs-links`) names every absolute docs→docs
link and `--apply` rewrites the ones that resolve; it is advisory and script-only, not part
of `./dev health` — a dead target is never rewritten (it belongs to the sweep queue), and a
generated doc is refused (its generator emits the relative form). Machine-absolute paths
(`/home/.../app/...`) are deliberately not rescued: they resolve under the repo root and
report broken identically in every checkout, so the doc gets fixed rather than the
alternative style preserved. **Relative paths** are resolved relative to the source file's
directory; if that misses, they are retried relative to the repo root — a tolerance for the
no-leading-slash spelling (`docs/patterns/linter_rules.md`), not a third form.
**External URLs** (`http://`, `https://`, etc.) and anchor-only links (`#section`) are skipped.
**`%20`-encoded destinations are decoded** before resolution, so a correctly-encoded
citation of a file whose name contains spaces resolves instead of reporting dead.
**A separator-less destination inside code is not a link:** a PEP 695 generic header in
a fence (`class X[T: Bound](Protocol):`) or a literal `[text](url)` in a code span parses as
`[…](Word)`, and neither the raw-space guard nor the placeholder vocabulary can see it. It is
skipped only in that context — the same `[license](LICENSE)` in prose stays checkable,
because CommonMark allows it and a moved `LICENSE` must still report. Code spans are found by
the CommonMark backtick-string rule over the whole file with fences masked (a span may cross a
line ending; escapes are not processed inside one), never by counting backticks.

**Four exclusions, every one visible (PRs B1 + B3).** A check reporting 871 findings is
one nobody reads — but a check that goes quiet without saying so is worse, so each
exclusion prints its count on **every** run, zero included:

| Exclusion | Mechanism | Why |
|---|---|---|
| Freeform notes + templates | `FREEFORM_FILES` / `TEMPLATE_FILES` (explicit FILE lists) and `TEMPLATE_DIRS` in `scripts/health/dead_doc_links.py`; skipped in `get_md_files()` | Links unvalidatable by construction — working notes citing an Obsidian vault outside the repo; template paths a reader substitutes. ⚠️ FILE-scoped for `docs/design-principles/` and for `docs/decisions/ADR-TEMPLATE.md`, never the directory: both also hold maintained content whose dead links are genuine rot |
| History directories | `HISTORY_DIRS` (`docs/migrations`, `docs/roadmap/done`, `docs/investigations`, `docs/Reviews`, `docs/design-handoff`); skipped in `get_md_files()` | Dated records of a past state, where a dead link is the record being **faithful** — the file really was there when the record was written — or, for `docs/design-handoff/`, a design record whose own header says "do not follow as instructions". Directory membership IS the classification, so this one is a directory carve-out (Mike's ruling, 2026-09-01; `design-handoff/` added 2026-09-20). ⚠️ `docs/roadmap/done/` and never `docs/roadmap/`: the live half is "what might still happen" and its dead links are ordinary rot |
| Registered application routes | Match against the **runtime route table** — `scripts/health/route_catalog.py` wires the real route tree onto a bare `fast_app()` with every service mocked (no Neo4j, no `.env`; ~3s, cached per process) | Docs cite app URLs (`/journals`, `/manifest.json`) with the same leading-slash spelling a repo path uses. The class is defined by MATCHING a live registration — never by shape, never by a hand-kept URL list. The table is read at runtime because the factories register through f-strings (`@rt(f"/{domain}")`, every CRUD / lateral / hierarchy factory) that no static pass can see — measured 2026-09-19: 475 literal paths against 891 registered. ONE catalog, two readers: § 9's route-claim scanner matches against the same object |
| `<!-- historical -->` markers | Exact-shape comment on the citation's line, honored only under `docs/decisions/` | An Accepted ADR mixes faithful narrative ("we deleted X") with standing contract ("the chokepoint lives at X"), so the opt-out is per citation rather than per file. It skips a marked citation **only when the target is dead**, and a marker that skipped nothing is itself reported — the SKUEL026 inversion. That is what a blanket ADR carve-out could not offer, and why it was refused |
| `<!-- planned -->` markers | Same mechanism, honored only under `docs/roadmap/` (the live half — `done/` is carved out of the scan entirely) | A live roadmap doc cites the files it intends to CREATE, and `not exists()` looks identical for a deleted file and an unbuilt one. Measured 2026-09-02: 8 of the 14 live-roadmap findings. ⭐ Chosen over leaving them reported because it **self-retires** — when the file is built the marker suppresses nothing, so the same inversion reports it and a permanent dead link becomes a build-completion signal (Mike's ruling, 2026-09-02) |

**Two markers, one mechanism.** `MARKERS` in `dead_doc_links.py` is a registry of
`MarkerSpec(name, scope_dirs, asserts)`, and spelling, pattern, scope, skip-counting and
stale-reporting all derive from it — deliberately, because two near-identical marker
implementations would be two copies of one contract free to drift. Their **scopes are
disjoint**: a `planned` marker in an ADR is inert and reported, and so is a `historical`
one in the live roadmap. Skips print on their own line each, never summed — they exclude
for opposite reasons (*was* there / *not yet* there).

**The marker, in one line:** put `<!-- historical -->` on the line whose citation names a
deleted thing as what-was, or `<!-- planned -->` on one naming a file the plan will
create. The grammar is the whole comment, matched exactly — a payload
(`<!-- historical: see ADR-054 -->`) or a different case is **not** a marker and its
citation stays red, which is the fail-safe direction. It is **line-scoped**: one marker
covers every dead citation on its line, so a line mixing narrative with a standing
contract must be split before marking. Writing the marker inside backticks, or anywhere
in a fenced block (delimiter lines included), names it without being it — which is how
this page can document it at all (the same problem `stale_names.py` solves with
`SKIP_FILES`, answered here without a registry).

**Special callout:** When `docs/INDEX.md` has broken links, the output highlights it:
```
⚠  docs/INDEX.md has 24 broken reference(s) — update the index to match current files
```

**When references break:**
- A file is renamed or deleted but the docs aren't updated
- A skill directory is listed in the index before it's created
- A test file referenced in a doc is deleted after the test is removed

#### The `[line]` pass — `file.py:N` is a claim the other passes cannot see

A `file.py:N` citation fails the path shape test on its colon, so the backtick, bare
and fence passes never extract it — to them a `:N` citation of a **deleted** file is
invisible, and a citation past the end of a live file is a claim no existence check can test.
The pass strips the `:N` / `:N-M` / `:N–M` / `:LN` tail (and reads the prose forms:
"line N of `f.py`", "`f.py` line N", "`f.py` (lines N–M)"), resolves the file — by path,
or for a basename-only or partial citation (`markdown_fences.py:1`,
`events/_orchestration_mixin.py:71`) by **unique suffix match over `git ls-files`** —
and then asserts every cited line number is within the file, every range of a
discontiguous citation (`adapters/inbound/csrf.py:78-92, 195-199`) included. Tracked files only, for the
direct path as for the suffix search, so a gitignored prototype in `plans/` named like
the module it copies can never satisfy a citation and the verdict is the same in every
checkout; the tracked set is the whole repository's, so a doc may cite a tracked file
beside the app (`../infrastructure/docker-compose.yml:52`). Five reasons, each printed with the row: `FILE_MISSING`,
`AMBIGUOUS_BASENAME (K tracked files end with x.py)`, `NOT_A_LINE` (a `:0` — numbering
starts at 1), `NOT_A_RANGE` (a descending `8-3`), `PAST_EOF (file has K lines)`. An
incomplete range (`:3-oops`) is not a citation at all.
Fences are read too — a `grep -n` sample cites lines the way prose does. An in-range
citation is **not verified**: the line exists; what it says is a read.

Markers apply as to every other kind. Measured on `72a2d945c` (2026-09-21, docs de-fiction
PR 6): 0 findings — the 29 measured on `c4c0b26fb` (2026-09-19; 15 past EOF, 11 missing
files, 3 ambiguous basenames) were repointed to the live line or, where an ADR cites the
code it studied at decision time, marked `<!-- historical -->` with the live pointer beside
the citation; re-measure with `./dev health-links`.

#### The `[code]` pass and the 807 → 908 step (PR #872)

The first three kinds are prose-shaped, and how-to guides are mostly *fence*. That
left a structural blind spot: `DOMAIN_LATERAL_SERVICE_QUICK_START.md` told readers to
`cp core/services/goals/goals_lateral_service.py …` for ~6 months after that file was
deleted (`e8818dc26`), and this checker reported **zero** broken references for it
across 13 maintenance sweeps (PR #870).

The gap was narrower than "fences are never scanned". `[bare]` detection is already
fence-blind, so a project-rooted *absolute* path inside a fence has always been
reported; only **relative** tokens were invisible — precisely the shape a copy-paste
shell instruction uses.

**The total moved 807 → 908. That step is the new pass, not new rot**, and it
decomposes as:

| Step | Total | Δ |
|------|-------|---|
| Baseline at `28e406602` | 807 | — |
| Extended placeholder guard (also applies to the older passes) | 806 | −1 |
| New `[code]` pass | 909 | +103 |
| Fixed this doc's own stale `ADR-030` sample, which the new pass caught | **908** | −1 |

Of the 102 remaining `[code]` reports, **96 are genuine** — mostly docs telling you to
`uv run python scripts/<gone>.py` or `pytest tests/<never-existed>.py`. **6 are known
false positives** that no structural rule catches: three `docs/roadmap/` forward
references annotated `(new)`/`(when implemented)`, two citations of an aspirational
`recording_rules.yml`, and one simulated `git status` sample in a git tutorial.
**Precision ≈ 94%**, measured over the whole candidate surface rather than a sample —
a widening only turns non-reports into reports, so the previously-unreported set *was*
the complete candidate surface (653 fenced tokens, 176 dead, 103 not already reported).

Excluding `docs/roadmap/` wholesale was considered and rejected: it would drop 3 false
positives but also a genuine one (a roadmap doc citing an `activity.py` under
`adapters/persistence/neo4j/backends/`, where the real file is `activity_backends.py`),
reintroducing exactly the doc-class blind spot this pass closes. The `(when implemented)` annotation is visible to the reader on the same line.

**Fence boundaries come from a CommonMark parser** (`markdown-it-py`, dev-only), not a
hand-written scanner. A scanner was tried first and accrued **five** container-handling
bugs in one review — blockquoted fences never opening, an unclosed quoted fence leaking
into later prose, a nested-quote fence not closing with its inner quote, a list-item fence
swallowing the document after a dedent, and a four-space-indented delimiter (an *indented
code block* under CommonMark) opened as a real fence. Each falsely reported ordinary prose
as `[code]`.

Worth recording why the migration happened late: a tree-wide differential against the
parser found **zero disagreements**, which read as "the scanner is equivalent" but only
ever meant "the corpus contains none of the shapes where they differ." All three
later-found shapes are absent from `docs/` today. Corpus-relative agreement is not
correctness. Swapping the parser in left the report byte-identical at 908.

Other latent gaps closed on review (Codex, PR #872), each with a measured tree-wide delta
of **0 dead refs** — they widen *coverage*, not the count:

- **Blockquoted fences** (`> ` before the delimiter) never opened, so quoted examples were
  skipped whole. One lives at `UNIFIED_RELATIONSHIP_SERVICE.md:318`; 4 previously-invisible
  lines are now scanned, none holding a path token today.
- **`./`-prefixed paths** (`cp ./core/services/base_service.py`) start with neither `/` nor a project
  directory, so the guard dropped them. 8 such tokens exist tree-wide, all currently live.
- **Dedup is keyed on the resolved target, not the raw string.** Once the dot-slash form
  became checkable, the backtick pass reported it while `[bare]` independently matched its
  leading-slash tail — one defect, two lines. Two spellings of one dead file on one line are
  now one finding; two different dead files on one line remain two.

Placeholder shapes are rejected by `_is_documentation_stand_in`, **one predicate that
all four passes call** — syntactic markers (`{domain}`, `<name>`, `*`) plus a lexical
vocabulary for the prose convention (`your_service.py`, `test_foo.py`,
`alpine.X.Y.Z.min.js`) and for the metavariables a naming-convention doc uses for its own
examples (a `_NAME` suffix, an all-`X` token, a trailing `_X`, a `-name` segment).
Pairing the two vocabularies in one predicate is deliberate: they had drifted, with two
of the four passes consulting only the syntactic half, so a token already in the lexical
vocabulary was reported anyway. That vocabulary only ever *subtracts* reports, so a gap
in it costs one noisy advisory line rather than a false failure — never invert it to
decide something *is* broken. ⚠️ Widen an entry only against the whole tree: "reject any
uppercase stem" was measured and refused, because SHOUTING_SNAKE_CASE names ~200 real
docs here. Every entry is pinned by `tests/unit/scripts/test_dead_doc_links.py`, which
also pins all four cells of the {inline, fenced} × {relative, absolute} matrix and that
every pass reaches both vocabularies.

---

### 3. `stale_names.py` — Deprecated Identifiers in Doc Code Blocks

Scans **code blocks only** (fenced ` ``` ` blocks and inline backtick spans) in all docs for identifiers that have been renamed or deleted. This file itself is excluded (`SKIP_FILES` in the script) — documenting the scanner requires naming tracked identifiers as examples.

```
Stale Name Scanner
============================================================
Rules: 67 renamed identifiers, 21 deleted identifiers

  docs/architecture/ENUM_ARCHITECTURE.md
    L 822  KuType → EntityType
    L 823  KuStatus → EntityStatus

  CLAUDE.md
    L  47  KuTaskCreateRequest → TaskCreateRequest
    L 945  [DELETED] ProfileLayout
               reason: deleted — use BasePage(page_type=PageType.CUSTOM)
```

**Why code blocks only:** Prose mentions like "we renamed `AiFeedback` to `ActivityReport`" are legitimate historical context. Only code *examples* using the old name need updating.

**What's tracked:** the `RENAMED` and `DELETED` dicts in the script, and nothing else. Print them:

```bash
./dev health-names --list
```

A key is whatever literal a doc would write — an enum member (`EntityType.OLD_VALUE`), a class (`OldClassName`), a method or field (`old_method_name`), a module or package (`old_module_name`), an attribute path (`OldService.old_attribute`), or an import prefix (`from old.module.path import`). Which dict a given retirement belongs in, and how matching treats neighbors and prefixes, is covered under **Maintaining `stale_names.py`** below.

**This document deliberately does not mirror those dicts.** It is the sole `SKIP_FILES` entry, so a summary here is the one copy in the repo that no check can score. The "as of 2026-03-03" table that stood here until August 2026 had drifted into four wrong entries — a rename pointed at the wrong replacement, and three renames filed as deletions, one of which the same table also listed correctly as a rename six rows above.

---

### 4. `validate_cross_references.py` — Skill↔Doc Cross-References

Validates bidirectional consistency between skills and documentation, and detects stale skills whose primary docs have been updated since `last_reviewed`.

**Doc→skill links live in `related_skills:` frontmatter.** That field is the canonical representation — the same one `skills_validator.py` validates, `sync_cross_references.py` projects into doc bodies, and `generate_cross_reference_index.py` indexes. Prose `@skill` mentions are *not* links: until PR #1023 this script read only prose, which made the two halves of the system invisible to each other (and counted `@pytest.fixture` in a code block as a link).

```
Cross-Reference Validation Report
================================================================================

📊 Statistics:
   Total skills: 30
   Total docs scanned: 410
   Skill references in docs: 116
   Doc references in skills: 108

✅ Bidirectional Links: 86/116 (74.1%)
❌ Broken Links: 0
⚠️  Missing Reverse Links: 52
🔵 Stale Skills: 0
ℹ️  Orphaned Docs: 321
ℹ️  Skills Without Docs: 2
```

**What it checks:**

| Check | Severity | Meaning |
|-------|----------|---------|
| Broken skill reference | ❌ Error | A name in a doc's `related_skills` doesn't exist in `skills_metadata.yaml` |
| Broken doc link | ❌ Error | Doc in `skills_metadata.yaml` doesn't exist on disk, or a `related_adrs` entry resolves to no single ADR — a bare number that matches several files is refused, never guessed (`scripts/adr_links.py`) |
| Missing reverse link | ⚠️ Warning | Unidirectional reference (A→B but not B→A) |
| Orphaned doc | 🔵 Info | Doc declares no `related_skills` at all |
| Stale skill | 🔵 Info | A primary doc's last commit falls on a later UTC day than `last_reviewed` (the calendar of the docs' `updated:` stamp) |

The orphaned/skills-without-docs counts are printed in the statistics block because the listings below them are truncated — read the count, not the length of the list.

**Verbose mode:** `uv run python scripts/validate_cross_references.py --verbose` includes orphaned docs and info-level issues.

**Errors-only mode:** `uv run python scripts/validate_cross_references.py --errors-only` for CI (exit 1 if errors).

---

### 5. `mypy_suppressions.py` — Dead MyPy Suppressions

The mypy counterpart to SKUEL026. SKUEL026 flags any `# skuel-lint: disable=...` comment that suppresses nothing; mypy had no equivalent, so its suppressions drifted unwatched until PR #876 swept them by hand. This makes that sweep repeatable.

```
MyPy Suppression Auditor
============================================================
14 suppression scopes, 8 (scope, code) pairs to verify.

Load-bearing disable_error_code entries:
  ● arg-type suppresses 2449 errors
      pyproject.toml:355  module = [tests.*]
      in: tests/unit/services/test_user_entry_service.py (80), and 287 more files
      msg (95x): "Argument "uid" to "Curriculum" has incompatible type "str"; expected "EntityUID""
  ● misc suppresses 8 errors
      pyproject.toml:313  module = [adapters.persistence.neo4j.backends...]
      in: adapters/persistence/neo4j/backends/activity_backends.py (6), adapters/persistence/neo4j/backends/curriculum_backends.py (2)
      patterns: ...activity_backends (6), ...curriculum_backends (2)
      msg (8x): "Definition of "get_related_entities" in base class "_RelationshipQueryMixin" is incompatible with definitio..."

✓ No dead mypy suppressions (8 entries verified load-bearing, 2 pattern memberships probed)
```

The `in:` line is mypy's own file attribution; the `patterns:` line is each pattern's probe-measured share; the `msg` lines are mypy's messages verbatim — put there so the human-written rationale comment above the entry can be checked against what the code actually suppresses (that comment drifted twice, #883 and #1000, while the entry itself stayed load-bearing).

**What it reports:**

| Finding | Meaning |
|---------|---------|
| Vacuous `disable_error_code` entry | The code currently suppresses 0 errors in that scope — it will silently eat the FIRST real violation someone writes |
| Unused override section | A module pattern matching nothing, taken straight from mypy's own `unused section(s)` note |

**What counts as a scope.** Both the global `[tool.mypy]` table and each `[[tool.mypy.overrides]]` block. The global table is the widest suppression there is — it silences a code across every checked file — so auditing only the overrides would leave it invisible behind a clean report. This repo has carried a global entry before; the note atop its `[tool.mypy]` table records the deletion.

**How it measures.** For each (scope, error code) pair it writes a copy of `pyproject.toml` with that one code removed from that one scope, runs `uv run mypy .` against it, and attributes errors by the trailing `[code-name]`. The generated config is re-parsed with `tomllib` and checked against the intended edit before it is trusted. Multi-pattern blocks then get one further run per module pattern: an appended override carrying only `module = [<pattern>]` and `enable_error_code = [<code>]` — a *later config-level* enable lifts an earlier block's per-module disable (measured on mypy 2.3.0). A pattern earning 0 is a finding: its membership suppresses nothing and only stands to eat that pattern's first violation. Note the CLI spelling cannot do this — `mypy --enable-error-code X` sits below per-module config sections in mypy's precedence, so a hand-probe with the flag reads as a clean pass over a scope that disables the code. Probe by editing config (best: by running this script); see `docs/patterns/mypy_pragmatic_strategy.md § Probing Whether a Suppression Is Still Needed`.

**Why the unit is the pair, not the code.** PR #876 measured by stripping every code at once and attributing by code, then confirming each zero individually. That is necessary but not sufficient: what you delete is a (scope, code) pair, and `misc` is currently disabled in two different scopes. An aggregate reading of `misc 32` cannot tell you whether both earn it or whether all 32 sit in one — in fact they split 24/8. The aggregate survives as `--census`, which refreshes the backlog figures quoted in `pyproject.toml` and is explicitly not evidence for a deletion.

**Fail-safe direction:** it under-reports rather than over-reports. Stripping one pair can only surface errors inside that scope, so a non-zero count proves the entry is load-bearing, and every zero is confirmed by the run that isolates it. That holds only for runs that *completed*, so any mypy invocation the script cannot prove finished aborts the whole audit — a crashed mypy prints no errors, and an empty error set is indistinguishable from a clean one. An aborted audit reports nothing; it never reports zero.

**Exit codes** — unlike the other four checks, this one distinguishes *found something* from *could not measure*:

| Code | Meaning |
|------|---------|
| 0 | Clean |
| 1 | Confirmed findings, and nothing else |
| 2 | The instrument could not measure (incomplete mypy run, malformed config, any unexpected exception) |

Exit 1 is load-bearing: the scheduled workflow opens an issue on it asserting dead suppressions were found, so every non-finding outcome — including Python's default status for an uncaught exception — is mapped to 2 instead.

---

### 6. `duplicate_headings.py` — Repeated Headings Under One Parent

**What it finds:** two headings with the same text, at the same level, under the same
parent — the shape a superseded section leaves when it outlives its replacement.

**Why `git grep` does not cover it:** the duplicate is found by *position*, not by string.
Grepping the heading text returns both copies and looks correct; you have to notice there
are two, in a file long enough that nobody scrolls it end to end. PR #1153 shipped two
`## PR-5` sections that way, and a stale `### EventHandlerService` catalog entry had been
sitting in `SUB_SERVICE_CATALOG.md` describing six domains where the live one described
seven.

**The scoping rule is the whole design.** Measured over the authored corpus:

| Rule | Hits |
|---|---|
| same text anywhere in the file | 137 — unusable |
| same text + same level + **same parent** | 3 — this rule |

The 134-hit difference is legitimate structure: `### Tests` under each of five PR sections
is good writing, not a defect. Only a repeat under the same parent means two headings claim
to be the same section of the same outline.

**Two deliberate narrowings**, each pinned by a test so a later reader does not "fix" them
back into false positives:

- **Setext headings are ignored.** An unfilled ADR template writes `**Pros:**` above an
  empty `-` bullet, and CommonMark reads a lone `-` after a paragraph as a setext underline
  rather than a list item — so the bold label renders as an `<h2>`. Four such phantoms exist
  in the tree; they are a template artifact, not an authored section. (They are also a real
  minor rendering bug in `ADR-TEMPLATE.md`, for whoever fixes that template. The count was
  eight until PR B4 deleted `ADR-010`, an unfilled copy of the same template.)
- **Blockquoted headings are ignored** — quoted material is someone else's outline.
- **Headings carrying inline HTML never match** (they still scope their children). The
  walker cannot know what a raw tag renders to: `## A<br>B` collapsed to `AB` and
  collided with a real `## AB`. Modelling each tag's contribution would risk a false
  positive per tag modelled wrong, so they are excluded — the cost is a missed
  duplicate between two identical HTML-bearing headings, which is the acceptable
  direction for an always-on gate.

**Scope:** `docs/` + `.claude/skills/`, excluding `docs/design-principles/` — that tier
holds pasted transcripts and raw working notes where a repeated `## next` is faithful
capture. The exclusion is by scope, not suppression: the run prints how many files it
skipped.

**Comparison is on RENDERED text**, so `## Setup` and `## **Setup**` are one heading in
two costumes — the shape where a replacement reformats its title and the superseded
section survives underneath. It is also an anchor collision: GitHub derives anchors from
rendered text, so both resolve to `#setup`, and two headings colliding there are the same
section as far as any link is concerned. Links, code spans and image alt text all
collapse to their displayed characters; internal whitespace is collapsed the way HTML
collapses it (`## Quick Start` and `## Quick  Start` are one heading); and the result is
NFC-normalised, so precomposed `Café` and its decomposed twin are one heading too. A heading that
renders to **nothing** never matches — an empty key cannot identify a section, and it is
where an unrecognised inline token would otherwise turn into a false positive — but it
still occupies the outline, so two untitled image headings each holding a `#### Setup`
keep those subsections in separate scopes.

**Headings come from the CommonMark parser, never a regex** — the sibling
`markdown_fences.py` documents what hand-rolled Markdown scanning costs.

**Run:** `./dev health-headings`

---

### 7. `docs_updated.py` — Rotted `updated:` Frontmatter Stamps

**What it catches:** a doc whose frontmatter `updated:` no longer reflects when the
file actually changed — because the pre-commit stamper was bypassed with
`--no-verify`, uninstalled, or silently stopped running.

**Why the field is worth guarding at all.** Measured 2026-08-29 across 411 docs: 192
carried no `updated:` at all, and **194 of the 219 that did were stale** — one by ten
months. A hand-maintained date field does not survive contact with a codebase; the
pre-commit stamp (`scripts/stamp_docs_updated.py`) makes it true by construction, and
this check is what makes "by construction" verifiable rather than assumed.

**The comparison is a rot threshold, not an equality check.** `gh pr merge --squash`
builds the final commit server-side where no local hook runs — and rewrites the
*author* date as well as the committer date, so "compare the author date instead" is
not an escape hatch. A correctly stamped doc therefore trails its own merge commit by
the review latency, and an equality check would red the gate on every merge. The
window is `ROT_WINDOW_DAYS = 7` in `scripts/docs_updated_field.py`: at least the worst
realistic squash latency plus a day of timezone-boundary skew, and far below the rot
it exists to catch (149 of the 162 docs stale on 2026-08-31 lagged by over a week).

**Six verdicts, structural ones first.** `malformed` / `missing` / `duplicate` /
`unparsable` / `future` are checked before the date comparison, because a doc with no
usable date has no lag to report and calling it "stale by N days" would be a lie.
`malformed` means the document opens a `---` fence it never closes: `split_frontmatter`
calls that "no frontmatter", which is right for a reader and dangerous for a writer — the
stamper would prepend a second, valid block and the author's `title:`/`status:`/
`related_skills:` would silently become body text. The stamper refuses those and prints
which files it skipped; it still does not block the commit, and this check names them. The `missing` check
carries the guard's main target: a doc committed with `--no-verify` can arrive with no
`updated:` at all, and then there is no date that predates anything — a
comparison-only checker stays green on exactly the bypass it exists to catch. The
`future` check is the upper bound: without it `updated: 2099-01-01` passes forever and
masks every unstamped edit until the date arrives.

**Stamp-only commits are skipped, permanently.** The one-shot backfill that seeded
this corpus became the newest commit for every file it rewrote, so compared naively
every historical date it wrote predates it and the check would fail on nearly the whole
corpus. The rule is stated permanently rather than as a hardcoded SHA, so any future
stamp-only commit gets the same treatment.

**A commit qualifies only if normalising both of its blobs to the same date makes them
equal.** `apply_stamp` writes only the leading frontmatter block, so anything else that
differs survives the normalisation — which makes the test positional by construction and
handles all four write shapes (rewrite, requote, insert-into-block, create-block) with no
special cases. Two weaker formulations were tried and both let real edits through:
"every changed diff line is a fence or a blank" classified a commit that merely deleted
two blank lines as stamp-only, and requiring a changed `^updated:` line still could not
tell *where* that line sat — so a commit editing only the body `updated:` *example* in
`docs/README.md` counted as stamp-only, and the real edit stayed invisible to the check
indefinitely. Deciding it from content rather than from diff text also needs no
`git log --name-only`, which could never have answered this at all: it emits paths, not
lines. Hence the two-stage traversal in `docs_updated_field.load_history` — `--numstat`
shortlists commits small enough to *possibly* be stamp-only, and only those pay for the
blob comparison.

**Scope is `app/docs/**/*.md`.** Skills are excluded (`SKILL.md` already carries
`last_updated`, and the cross-reference validator reads a human-set `last_reviewed` — a
third date key would be a duplicated fact, and auto-stamping a *review* date destroys
its meaning); root `AGENTS.md`/`CLAUDE.md` are excluded (always-loaded instruction files
read in full, not sampled for freshness). `docs/roadmap/done/` and other pinned archives
are **not** exempt: an unedited doc's stamp already matches its last substantive commit,
so the check is free on them, and an exemption would only open a hole.

**Machine-generated docs are excluded, and say so themselves.** A doc whose first 15
lines *assert* that it is generated — "this file is auto-generated", the shape both real
artifacts use — is skipped, because a date written into generated content describes
nothing: the next regeneration overwrites it, and the check would then report a correctly
regenerated file as missing its key. Where the artifact is drift-tested the stamp is
actively destructive — the backfill put a block on `reference/BASESERVICE_METHOD_INDEX.md`
and `test_generate_method_index.py`, which byte-compares it against a fresh render, went
red at once. ⚠️ **This exemption does not claim every excluded artifact is drift-tested.** Both
currently are — `CROSS_REFERENCE_INDEX.md` had no such test until
`test_generate_cross_reference_index.py` closed that gap — but the exclusion never
depended on it: a stamp would not have noticed drift either, since each generator
rewrites its file wholesale. Drift detection belongs to the generators. The rule reads the same banner
a human reads rather than keeping a list of generated paths, which would be a catalog
copy that rots the first time a generator is added. It matches a self-assertion rather
than the bare phrase, because the consequence runs the wrong way: a hand-maintained doc
caught by a loose match ("this file is NOT auto-generated", "this guide explains
AUTO-GENERATED indexes") is dropped from the guard permanently and *silently*, while a
generated doc that omits the banner merely breaks its own drift test on the first stamp,
loudly. Header-scoped for the same reason — over the corpus, an unqualified whole-file
substring matches 12 files against the 2 real ones. The excluded paths are **named** on
every run, not just counted, so a wrong exclusion is discoverable rather than silent.

**It refuses to run in a shallow clone.** Staleness is decided from per-file commit
history, and `actions/checkout` fetches a single commit by default. In that repository
every doc's only commit is HEAD: if HEAD touched docs, all of them date from it and the
check reports the whole corpus stale (measured: 343 of 410 in a depth-1 clone); if HEAD
did not, no file has any history and a naive walk reports a clean green having checked
nothing. It exits **2** — distinct from 1 (found defects) — because "could not measure"
and "measured, all clean" must never be the same signal. `weekly-janitor.yml` sets
`fetch-depth: 0`; the refusal exists so the next workflow that forgets fails loudly
instead of publishing a number. A tracked doc the traversal never saw is refused for the
same reason — it means the file list and the history were joined on different path bases.

⚠️ **`updated:` is evidence of freshness only within this window, and only because this
check runs.** Do not cite the field as staleness evidence anywhere else.

**Run:** `./dev health-updated`

---

### 8. `secret_scan_floor.py` — The Secret Scan's False-Positive Floor

Runs `scripts/git-hooks/secret-scan.sh` against **every tracked text file**, as if each
line were newly added, and fails if it reports anything. Nothing in the repository is a
credential, so any finding is a false positive.

```bash
./dev health-secrets
```

**Why a corpus sweep when the scan has 150+ unit tests.** Because it shipped two
false-positive regressions that only a corpus run caught, and both slipped for the same
reason: every fixture in the test file shared a property that dodged the code path under
test. The clearest was a POSIX bracket bug — `[[:space:],}\]]`, where a backslash is not
an escape inside a bracket expression, so the value-terminator parsed as "a terminator
*followed by* a literal `]`". It reported `.env.example`'s commented `ANTHROPIC_API_KEY`
line. No unit test saw it, because every interpolation negative in the file either ended
the line (satisfying `$`) or sat under the length floor, so none of them exercised the
terminator at all.

Fixtures are written by one person, at one moment, with one idea of what the input looks
like, so they share blind spots by construction. The corpus does not — it holds env
templates, compose interpolations, docs placeholders, lockfile digests and dict literals
that nobody wrote as test data. **The general form: a checker that runs over the
repository's own content should be tested against that content, not only against
fixtures.**

**Why it matters more than a cosmetic false positive.** A scan that blocks a legitimate
commit gets bypassed with `SKUEL_ALLOW_SECRETS=1`, and a fence everyone routes around has
stopped being a fence. The floor protects the scan's credibility, which is the only thing
keeping it switched on.

**It refuses to be vacuous.** Before trusting a clean sweep it plants a synthetic
credential and fails if the scan misses it — a sweep that reports clean because the
scanner is broken is worse than no sweep. That is the same fail-closed rule the scan
itself follows: a checker with nothing to check for must never report success.

**When it fires,** the fix is either the pattern or the value: make the value a
recognised placeholder (empty, containing `your-`, wholly angle-bracketed, or under 20
characters), or narrow the rule that matched. Never add a suppression — the whole point
is that the corpus is the honest test set.

**See:** `/scripts/git-hooks/README.md` § The secret scan.

### 9. `route_claims.py` — Docs That Name Routes the App Does Not Register

A doc or skill that describes `/ku` when no handler serves it is fiction the link checker
cannot see: § 2 tests link *targets* and repo *files*, and a route is neither. This
scanner reads the **inline code spans** of the same corpus (`dead_doc_links.get_md_files()`
— its carve-outs inherited) and matches each URL-shaped span (`` `/api/tasks/create` ``,
`` `POST /api/user-entries/upload` ``) against the runtime route catalog § 2 already
consumes (`scripts/health/route_catalog.py`; `{param}` segments wild on either side, so a
pattern doc's `/api/{domain}/create` matches `/api/tasks/create`).

```bash
./dev health-claims                                    # per-file fiction counts + every class total
uv run python scripts/health/route_claims.py --all     # every fiction site: file:line  METHOD /path
uv run python scripts/health/route_claims.py --class history --all   # any class: fiction, history, family-prefix, relative-suffix, negated
uv run python scripts/health/route_claims.py --file docs/patterns/your_doc.md …   # a sweep PR's ride-along: only these files
uv run python scripts/health/route_claims.py --fences  # advisory view of route-shaped string literals inside fences
```

**Every claim lands in exactly one class, and every class prints its count on every run,
zero included** — a class that goes quiet without saying so is what a rotted narrowing
looks like from the outside:

| Class | Rule | Tier |
|---|---|---|
| `matched` | registered — exact, or wildcard-segment | — |
| `fiction` | unmatched, not negated, no history signal on the line | the sweep queue; the only class that could ever gate |
| `history` | unmatched, and the line carries a `history_in_code` signal (its `classify` — one vocabulary, imported, never copied) — whatever shape the route has | printed; the line is `history_in_code --docs`'s to read |
| `family-prefix` | unmatched, strict prefix of ≥1 registered route (`/api/context` naming the door to `/api/context/*`) | printed, **never a skip**: `POST /api/tasks` is a prefix of `/api/tasks/create` and does not exist |
| `relative-suffix` | unmatched single segment that ends ≥1 deeper route (`/create` cited relative to a base named earlier) | printed, **never a skip**: `/ku` lands here through `/library/ku` and has no handler |
| `negated` | the **span** is the object of a present-tense negation: `` no `/x` ``, `` not `/x` ``, `` `/x` → 404 ``, `` `/x` is a 404 ``, `` `/x` returns 404 ``, `` `/x` does not exist `` | skipped, printed |
| `marker-skipped:<name>` | `<!-- historical -->` inside `docs/decisions/`, `<!-- planned -->` inside live `docs/roadmap/` — § 2's `MarkerSpec` registry, not a second grammar | skipped, printed per marker, never summed |

**The negation is span-adjacent, never line-scoped.** A negation token elsewhere on the
line says nothing about this span: a line asserting a dead route "requires `@require_admin`"
is fiction however many "no"s the rest of the sentence carries. The nine corpus lines a
line-scoped grammar would skip are `tests/unit/scripts/test_route_claims.py`'s cases, both
directions — the span-scoped grammar skips two of them and hides none.

**Not every leading-slash span is a claim.** Rejected before matching, each pinned with a
positive and a negative case: spaces and backticks; regex / glob / shell characters; an
Uppercase segment (another vendor's API); filesystem prefixes and bare mounts (`/home/…`,
`/opt/…`, `/conf`, `/swapfile`, `/etc`); repo top-level directories cited as paths
(`/services_bootstrap`, `/services_bootstrap/x`); a `PROJECT_PREFIXES` span carrying any
file signal — an extension, a line number, a template or elision marker, or a path that
exists in the tree, read with query, anchor and trailing slash dropped (the
`/ui/analytics/*` routes share the `/ui/` prefix with the `ui/` package and carry none, so
they stay claims — and so does a citation of a directory no longer in the tree, which no
other pass reads and which reports here as fiction); any span § 2's `_looks_like_local_path` accepts
(a leading-slash citation of a `.py` module — the backtick pass resolves it as a file, then
as a route, then reports it; the same predicate, so a span is one reader's or the other's,
never both — unless a verb is written: `GET /manifest.json` is a claim, since the link
checker never reads a span with a verb in it); a
trailing-slash `docs/` subdirectory (`/patterns/`); a metavariable first segment
(`/{domain}/…`, `/domain/…`, `/section/…`); an all-numeric span (`/100`, a column header);
and anything `_is_placeholder` rejects — **not**
`_is_documentation_stand_in`, whose template-marker half rejects `{uid}`, which every
parameterised route carries.

**One marker ledger.** A marker that skips nothing is rot in the marker, and that verdict
is computed **once**, in § 2's `check_file`: its ledger consults this scanner, so a marker
is stale only when it covers neither a dead link nor a dead route claim — and
`./dev health-links` is where the stale marker reports. This scanner prints its skip
counts and points there.

**The catalog carries its own positive controls.** `fast_app()` installs a root static
catch-all (`/{fname:path}.{ext:static}`) that bootstrap strips before wiring; normalised
it is `/{}` and matches **every** single-segment claim — there is no `/ku`, no `/home`,
no `/sel`, and a probe that kept the catch-all read all three as registered.
`tests/unit/scripts/test_route_catalog.py` pins the
catch-all's absence by name and holds controls in both directions — known-dead paths
must not be registered, known-live factory paths must be — and prints the size of the
static-vs-runtime gap without ever asserting it equal.

**Advisory: exit 0 always — the `fiction` class stays advisory, ruled 2026-09-22.**
Promotion to `./dev health` red (never CI) required two sweep PRs each re-measuring ≥95%
fiction precision on a fresh 30-item draw. Both came in under the bar: **15/30 = 50%**
(PR 3, seed `docs-defiction-pr3`, population 127) and **17/30 = 56.7%** (PR 4, seed
`docs-defiction-pr4`, population 92), so the arc took the written alternative — record the
number, leave the class advisory. `family-prefix`, `relative-suffix` and `history` were
always printed-only.

The false positives fall in the same classes in the same order on all three measured sets
— draw 1: history-vocabulary 9 · negation 2 · dead-directory citation 2 ·
planned-without-marker 1 · segment-vocabulary 1; draw 2: 5 · 2 · 3 · 2 · one two-segment
relative citation; PR 6's 44 touched sites: 9 · 8 · 3 · one shape miss. **The two biggest
classes are grammar this scanner deliberately does not carry.** History vocabulary is
`history_in_code.classify`'s one vocabulary, imported rather than widened — a second,
looser token list here is how two vocabularies drift apart. Negation is span-adjacent by
design — a line-scoped grammar hid real fiction in the corpus lines
`tests/unit/scripts/test_route_claims.py` pins. Widening either would move the number
without making the scanner more right, which is the trade this arc refused three times.

Measured 2026-09-21 on `72a2d945c` (docs de-fiction PR 6): 1648 inline claims — 1493
matched · **0 fiction** (the 44 ADR sites PR 5 left were fixed against a reproduced
successor where the section states the current contract, or marked `<!-- historical -->`
where it narrates — 28 marker-skipped, 0 stale markers) · 19 history · 22 family-prefix ·
41 relative-suffix · 42 negated · 3 planned; re-measure with `./dev health-claims`.

**Matching is directional and verb-aware.** A wildcard is wild in one direction per
match — the claim is an *instance* of the registration (`/api/tasks/{uid}/status`
serves `/api/tasks/abc/status`) or a *family* it belongs to (`/api/{domain}/create`
names `/api/tasks/create`), never both at once: crossed,
`/api/ku/related/{uid}` does not exist yet would read as served by
`/api/ku/{uid}/mark-studying`. And the runtime table
carries each route's HTTP methods, so there is no `PUT /api/events/{uid}/status` — the
route is registered for `POST` alone, and the claim is fiction. The near-miss classes are
verb-blind — printed, never matched, either way.

**Companion:** `./dev history-in-code --docs` is the same census `history_in_code.py` runs
over comments and docstrings, turned on Markdown prose — the queue the `history` class
hands off to. Advisory forever, not in the roster (it is a census, not a check). See
[HISTORY_IN_CODE.md](HISTORY_IN_CODE.md).


## Maintaining `stale_names.py`

This script is only as useful as its RENAMED/DELETED tables. **Update it whenever you rename or delete something significant.**

**Matching semantics:** keys refuse alphanumeric neighbors — `PageHead` does NOT fire on `PageHeader` — but underscore adjacency still matches, so deleted snake_case names are caught inside derived symbols (`sel_routes` fires on `create_sel_routes`). Keys ending in a non-word character (e.g. the trailing dot in `core.models.ku.`) prefix-match, so deleted-package paths work as before.

### When an old identifier is intentional

Some docs must name a retired identifier — an ADR's before/after table, an import-error string users search for verbatim, a doc that demonstrates this scanner, a frozen before/after snippet inside a still-maintained migration guide. Two exemption tiers exist; **each is audited so an exemption that hides nothing is a finding** (`test_stale_names_allowed_occurrences.py`, the SKUEL026 discipline). Reach for the narrowest that fits — never widen a whole file to force the count down (reverted in PR #986).

- **`ALLOWED_OCCURRENCES`** — a **counted** set of hits for one identifier on one **line** of one otherwise-scanned doc, keyed by the line's own text, so a line inserted or deleted elsewhere in the doc changes nothing. Every other line, every other identifier, and any hit *beyond the count* is still scanned, and an edit to the allowed line itself orphans its entry (the audit fails, the hit is reported). To add one, run `./dev health-names --verbose`: after a doc's reported hits it prints, for each line text with a reported hit, the whole entry for that text: every identifier its lines name, each with its count, granted hits included. Paste it under the doc's path in place of that text's present entry, if it has one, and put a rationale where each `Allow(...)` has `...`; `hits` defaults to 1. How the key is spelled, how `hits` counts identical lines, and how the audit holds each entry is the comment above the table in `scripts/health/stale_names.py`.

  ```python
  ALLOWED_OCCURRENCES: dict[str, dict[str, dict[str, Allow]]] = {
      "docs/decisions/ADR-0XX-example.md": {
          "| `LegacyType` | `NewType` |": {
              "LegacyType": Allow("before/after table — the ADR's subject IS this rename"),
          },
          # hits > 1 when the line names it twice (two inline-code spans) or the doc repeats it:
          "`ImportError: cannot import name 'LegacyType'` — search for `LegacyType`": {
              "LegacyType": Allow("verbatim import-error string users search", hits=2),
          },
      },
  }
  ```

- **`SKIP_FILES`** — one whole file, kept to exactly the scanner's own documentation (this file), audited section-by-section by `test_stale_names_suppression.py`.

There is deliberately **no directory-scope exclusion**. An earlier cut excluded `docs/migrations/` wholesale as a "frozen archive", but the premise is false: several migration guides are maintained and current-facing (they get updated to current names and swept by rename campaigns), so blinding the subtree would hide a genuine rename in them. Frozen snippets inside those guides get occurrence-level allowances instead — each individually audited.

### When to add a RENAMED entry

```python
# In scripts/health/stale_names.py

RENAMED: dict[str, str] = {
    # Add when you rename a class, enum value, method, or module
    "OldClassName": "NewClassName",
    "EntityType.OLD_VALUE": "EntityType.NEW_VALUE",
    "old_method_name": "new_method_name",
    "from old.module.path import": "from new.module.path import",
}
```

### When to add a DELETED entry

```python
DELETED: dict[str, str] = {
    # Add when you delete a class, module, or file that docs might reference
    "DeletedClass": "reason or replacement description",
    "old_module_name": "replaced by NewModule",
}
```

### When to archive an entry

Once a rename has been fully applied to ALL code and docs and the scanner reports zero violations for that entry, move it to the archive comment at the bottom of `stale_names.py`. This keeps the active tables lean.

---

## When to Run

| Trigger | Why |
|---------|-----|
| Before a major refactor | Establish a clean baseline |
| After renaming/deleting files | Verify docs stayed in sync |
| After a `ku/` monolith-style dissolution | Catch stale import paths in docs |
| Monthly maintenance | Catch slow drift |
| Before cutting a release | Ensure docs are accurate |

The `./dev health` scripts are fast enough to run on every commit if desired (a few seconds each); since 2026-08 they run weekly regardless via `.github/workflows/weekly-janitor.yml`, so drift no longer waits for someone to remember. `mypy_suppressions.py` runs a full type check per suppression, so it has its own weekly CI schedule (`.github/workflows/mypy-suppressions.yml`) and is worth running locally when editing `[tool.mypy]` config. The composed test run (`.github/workflows/composed-test-run.yml`, Mondays 05:00 UTC) keeps the same clock for the test suite itself — a session, not a scan, so its description lives in `TESTING.md`.

---

## Known Limitations

**`dead_modules.py`:**
- Dynamic imports (`importlib.import_module("some.module")`) are not detected — those modules will be incorrectly flagged as dead
- The orphan-package pass is import-graph only: a package reached solely through
  dynamic loading, or one whose only consumers are docs, will be flagged
- String-based module loading (plugin systems, `__import__`) is not detected
- Files imported via environment-specific wiring not in `scripts/dev/bootstrap.py` may appear dead

**`dead_doc_links.py`:**
- Relative links in template files may appear broken (the template is never at its "real" location)
- Links to anchors within files are not validated (only the file existence is checked)
- Links inside HTML comments or non-standard syntax may be missed
- The route catalog is the union over intelligence tiers (every service is a truthy
  mock when the route tree is wired), so a FULL-tier route cited from a CORE-tier
  checkout still matches — right for docs, which describe the product, not a tier
- A `file.py:N` citation whose line exists is reported as nothing: the pass proves
  absence (missing file, line past EOF), never that the line says what the doc says
- A link destination containing a raw space is treated as not-a-link (it is a Python
  generic subscript far more often than a path, and CommonMark does not allow one), which
  also means the `[text](dest "title")` form is skipped rather than checked

**`stale_names.py`:**
- Only catches names that are explicitly listed in RENAMED/DELETED — it won't catch names you forgot to add
- Prose mentions inside code blocks (docstring examples, prose in fenced blocks) are also checked, which may trigger false positives if a doc legitimately shows before/after migration history

**`mypy_suppressions.py`:**
- **Pattern verdicts are pair-restricted; file-level inline comments are a separate surface.** (The per-scope-only verdict was the former limitation here; per-pattern probes closed it 2026-08-09 — the five backend modules and the `examples.*`/`scripts.*` memberships they flagged were narrowed out the same day.) A probe's *explicit* enable can pierce a file-level `# mypy: disable-error-code` comment naming a parent code (sub-code inheritance, e.g. `assignment` over `method-assign`) and surface errors the block entry never suppressed — counting those would mark a vacuous membership as earned, so each pattern's verdict counts only its share of the pair's own errors and the extras are printed as a note. Attribution is reconciled by error identity: any pair error appearing in *no* probe aborts the audit. The residual gap is the inline comments themselves — file-level `# mypy: disable-error-code` comments are their own suppression surface, and this audit measures only `pyproject.toml` scopes.
- It measures what mypy reports **today**. A code that is load-bearing now can become vacuous later when the last violation is fixed, which is why the weekly schedule is not gated on `pyproject.toml` changing.

---

## Companion scripts

The checks themselves are `ls scripts/health/` — a tree here would be a third
copy of the roster. These are the *neighbours*, which no roster names:

| Script | Role |
|--------|------|
| `scripts/health/markdown_fences.py` | Shared CommonMark fence walker (links + names + claims + the docs census) and the frontmatter projection they mask by. A library, not a check — no `__main__`, so the parity test does not demand a roster entry for it |
| `scripts/health/route_catalog.py` | Shared runtime route catalog (links + claims). A library, same rule — the wired route table, cached per process, with the three matching relations both readers use |
| `scripts/docs_updated_field.py` | Shared stamp mechanics (guard + stamper + backfill) |
| `scripts/stamp_docs_updated.py` | Pre-commit stamper (hook check 0) |
| `scripts/backfill_docs_updated.py` | One-shot seed from commit history |
| `scripts/docs_relative_links.py` | Advisory docs→docs link-form sweep (`./dev docs-links`; not in health) |

`scripts/validate_cross_references.py` is the one check that lives *outside*
`scripts/health/` — the family is a roster, not a directory.

**Related:**
- `./dev health` — runs every check above except `mypy_suppressions.py` (weekly CI)
- `./dev bloat` — separate check for unused events/methods (different scope) — see [BLOAT_DETECTION.md](BLOAT_DETECTION.md)
- `docs/tools/AUTOMATIC_DOCS_CHECK.md` — post-commit hook for doc freshness
- `docs/user-guides/documentation-freshness.md` — unified user guide
