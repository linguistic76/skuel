---
title: "History-in-Code Sweep — the finder is built, the sweep is the queue"
updated: 2026-11-30
status: "sweep queue"
registered: 2026-09-03
trigger: "ride-along on any PR that opens a listed file, or a dedicated small sweep when Mike schedules one"
check: "./dev history-in-code --top 20 --verbose (code) and ./dev history-in-code --docs [PATH] (prose) — re-run, never paste"
---

# History-in-Code Sweep — the finder is built, the sweep is the queue

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

**The class.** A comment or docstring that narrates what the code used to do, which PR changed it
and when — a fix's story written into the code as proof of work, burying the rule the reader came
for. The rule stands once (CLAUDE.md § Docstring Philosophy · `DOCSTRING_STANDARDS.md`
Anti-Pattern 4 · AGENTS.md § Style, all #1243): present tense, no history; a pointer at the record
is fine, a retelling is not. The finder that measures it is `./dev history-in-code`
(`docs/tools/HISTORY_IN_CODE.md`): comments via `tokenize`, docstrings via `ast`, strings and log
messages unread; four signal categories (`pr_tag`, `pr_ref`, `date`, `phrase`), each ratified on
a hand-classified sample before it shipped. **Advisory by contract** — the signal arc's anti-goal:
never in `./dev quality`, pre-commit, `./dev health` or the janitor; exit 0 always. A prose lint is
itself noise and flow-blind; this is a census that orders a queue.

**Queue = `./dev history-in-code --top 20 --verbose`**, most hits first — re-run it, never work
from a pasted list. PR-sized slices like signal PR-C/D/E (#1239 / #1240 / #1241): one file, or one
coherent cluster across files, per PR. Each rewrite = the positive, present tense, plus a pointer
to the record; **the why is never deleted, only moved** — to the ADR, the `done/` doc or the commit
message. Drop a negative only once the positive stands beside it (the arc's per-site rule). Read
every hit: the known false positives — a date-typed field's format, a DSL example timestamp
(`activity_dsl_parser.py` is the exemplar), the lowercase "utilized" `used to`, an entity that
"was removed" at runtime — are reported on purpose and skipped on read. **There is no exemption
syntax to add**; a category measuring mostly false positives is dropped from the finder, not
annotated in the code.

**Measured 2026-09-03** (first run, on `ac1450beb` + the finder — the row's cell below carries the
re-measure command): `core/` 526 lines in 187 files of 782 scanned (pr_tag 11 · pr_ref 151 · date 227
· phrase 162); default scope (`core/ adapters/ ui/ services_bootstrap/`) 755 lines in 283 files of
1282 scanned. The #1243 grep baseline (385 / 149 with a PR# or date; 164 with four phrases) read
strings too and cast a narrower phrase net, so the two are not the same measure — the finder's
own first run is the baseline the sweep is judged against. Heaviest files on `core/`:
`tasks_core_service.py` 19, `search_router.py` 17, `activity_dsl_parser.py` 13 (10 of them
example dates), `ingestion_tracker.py` 12 — the queue's head.

Not registered in `detect_bloat.py` — a script is outside bloat scope. `docs/tools/HEALTH_CHECKS.md`
gains no line: the finder is not a health check and not in the janitor, by the anti-goal.

## Month-name dates — counted in `date`

The finder's `date` category reads a month-name date as well as an ISO one: a month's name,
full or abbreviated and in any case, before a 20xx year, with a day between or none —
`(January 2026)`, `streamlined Nov 2025`, `REMOVED JANUARY 2026`, `(November 26, 2025)`.
A note dated that way is in the queue the same command orders. What the form leaves is
listed in [HISTORY_IN_CODE.md](../tools/HISTORY_IN_CODE.md) § What `date` leaves.

**Measured 2026-11-30** on `02433a0a9`: `./dev history-in-code core/services` counts 516
lines in 191 files (pr_tag 3 · pr_ref 87 · date 344 · phrase 89), where the ISO form alone
counted 285 in 101 (date 113). None of the 231 lines the month-name form adds carries
another category, so they join the queue rather than overlap it. The composition-root sweep
(#1747) registered the shape here with a full-month grep — 208 lines in 124 files — and the
reader's 231 differ from it by three shapes: 24 lines with a day between month and year and
1 abbreviated month that the grep missed, and the 2 in `core/services/mixins/README.md`,
which are Markdown (`./dev history-in-code --docs core/services` reads them). Over the whole
default scope 398 prose lines carry a month-name date and the form adds 397 of them to the
count, the other one already counted for its `phrase` ("were removed in January 2026"); a
hand-classified sample of 70, one line per file, held 70 of history, and reading all 398
found 4 that are not — a report period's label format (`core/utils/report_periods.py`), the
date-format false positive the tool doc lists.

A month name inside a string or a log message is never read. This lists every month-name
line of a `core/services` `.py` file that the finder does not count; it printed nothing on
the day above:

```bash
comm -23 \
  <(git grep -n -i -E '\b(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?( [0-9]{1,2}(st|nd|rd|th)?,?)? 20[0-9]{2}\b' -- 'core/services/*.py' | cut -d: -f1,2 | sort) \
  <(./dev history-in-code --json core/services 2>/dev/null | jq -r '.files[] | .path as $p | .lines[] | select(.categories | index("date")) | "\($p):\(.lineno)"' | sort)
```

## The prose half — `--docs`

The same census over Markdown ([HISTORY_IN_CODE.md](../tools/HISTORY_IN_CODE.md) § `--docs`):
`./dev history-in-code --docs [PATH]` reads prose lines outside fenced blocks, frontmatter
skipped, through the same four categories and the same table. The rule is the same one — a live
doc states what IS and points at the record rather than retelling it — so this is one queue with
two readers, not a second sweep. Its scope is the link checker's corpus, so the history
directories are out by construction, and a `date` hit inside live `docs/roadmap/` is a case file
doing its job: reported, skipped on read, no exemption syntax. Read `docs/patterns/`,
`docs/architecture/` and the skills first, where a `phrase` hit is a pattern doc narrating its
past; the `--top` order over the whole corpus is dominated by roadmap case files and
`docs/INDEX.md`'s Completed table.

**The hand-off from the route-claim scanner.** `./dev health-claims`'s `history` class is this
queue's route-shaped slice — a line that names a route the app does not register AND carries one
of these signals is a retelling, not a claim. It is worked here, not in the fiction sweep, and
the fiction sweep is finished
([docs-defiction-pass.md](done/docs-defiction-pass.md), arc closed 2026-09-22). The two
instruments share one vocabulary: `route_claims` imports `history_in_code.classify` rather than
carrying a token list of its own.

Counts move with every PR: the dated figures above are each day's measure, not the queue —
run the commands.
