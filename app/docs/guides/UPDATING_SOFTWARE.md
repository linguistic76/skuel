---
title: "Updating Software: the update command, and what SKUEL does around it"
updated: 2026-12-19
category: guides
related_skills:
- python
related_docs:
- docs/decisions/ADR-067-dependency-upgrade-policy.md
- docs/guides/UV_GUIDE.md
- docs/roadmap/dependency-catch-up.md
- docs/development/PR_WORKFLOW.md
---

# Updating Software: the update command, and what SKUEL does around it

Updating a package is one command. An update PR in SKUEL often holds more than that command's
result. This page puts the two side by side: what the command does, what it cannot tell you, and
what the rest of the PR is for. The examples are the rows of the
[dependency catch-up](../roadmap/dependency-catch-up.md) of December 2026.

The rules themselves are in
[ADR-067](../decisions/ADR-067-dependency-upgrade-policy.md); the commands are in the
[uv guide](UV_GUIDE.md). This page explains why the rules ask for what they ask.

## The baseline: the update command

SKUEL names what it needs in two files and what it runs in two more.

| | The range (what may run) | The lock (what does run) |
|---|---|---|
| Python packages | `pyproject.toml`: `anthropic>=1.0.0,<3` | `uv.lock`: `anthropic` 2.20.0, with a checksum |
| JS packages | `package.json`: `"vitest": "^5.0.0"` | `package-lock.json` |

An update moves the lock. These are the commands, each run from `app/`:

| To update | The command | What it changes |
|---|---|---|
| Every Python package, inside its range | `uv lock --upgrade`, then `uv sync` | `uv.lock`, then the laptop's `.venv` |
| One Python package, inside its range | `uv lock --upgrade-package <name>`, then `uv sync` | the same |
| One Python package, to its next major | Lift the ceiling in `pyproject.toml` (`<2` to `<3`), then `uv lock --upgrade-package <name>`, then `uv sync` | `pyproject.toml`, `uv.lock`, `.venv` |
| Every JS package, inside its range | `npm update` | `package-lock.json`, `node_modules/` |
| The Python interpreter, to a new line | `uv python install 3.15`, `uv python pin 3.15`, then `uv sync` | `.python-version`, `.venv` |

Lifting a ceiling does not move a package by itself: the version already in the lock still fits
the wider range, and uv keeps it until it is asked to upgrade that package.

That is the whole of a software update as a package manager sees it. The command reads the
ranges, finds the newest release of each package that fits them all at once, writes those
versions to the lock, and installs them. When it succeeds, it has answered one question: **these
versions can be installed together.**

## What the command does not answer

The command works from version numbers and from what each package declares it requires. It does
not run SKUEL, and it reads nothing a package's authors wrote about the release. So four
questions are still open when it finishes:

1. **Does SKUEL still do the same thing?** A release can change what a function returns, what a
   default is, or what goes over the network, and still install cleanly.
2. **Do SKUEL's tests see the difference?** A test that replaces a library with a stand-in passes
   whatever the real library now does.
3. **Does every other place that names the version agree?** The lock is one place. CI, the
   container images and the type checkers each name versions too.
4. **Is this release one to take today?** A release published yesterday may be withdrawn
   tomorrow, and a release may carry a known vulnerability.

The rest of an update PR answers those four. How much work that is depends on the update, not on
the command, which is the same size every time.

## Side by side

| Step | The command alone | An update PR in SKUEL | Which question it answers |
|---|---|---|---|
| Choose the version | The newest that fits the range | The newest that fits the range **and is a week old** (`exclude-newer = "7 days"` in `pyproject.toml`, `min-release-age=7` in `.npmrc`) | 4 |
| A new major | Arrives with everything else if the range allows it | A runtime package SKUEL names has a ceiling below its next major, so its major arrives only when a PR lifts the ceiling. A few lines have no ceiling and say why beside them (ADR-067 § 1), and a package that only another package requires has no line here at all: its major can arrive with the routine pass, and is read there (row 2: `python-dateutil` 3 to 4) | 1 |
| Read what changed | Not done | The release notes and migration guide of the package, from the old version to the new, read against each place SKUEL uses it | 1 |
| Read the lock's diff | Not done | Every package that moved: none down, none younger than a week, none unrelated | 4 |
| Known vulnerabilities | Not checked | `./dev audit-deps` over both locks | 4 |
| Run the tests | Not done | The tests the change can reach, their totals compared with `main`'s. A Python update: the unit tier on the laptop, the whole unit and integration tiers in CI. A JS-only update: the JS tests and the CSS build, which CI's path filters start in place of the Python tiers | 1, 2 |
| A change tests cannot see | Not looked for | A test that fails on the old behaviour, or a check outside the tests (a real request, the pages opened in a browser) | 2 |
| Other places naming the version | Not touched | Changed in the same PR, and the list of such places kept in ADR-067 § 2 | 3 |
| A second reader | None | One review of the final commit before merge | 1 |
| A record | The lock's diff | The ledger row: what moved, what was measured, what was left open | all, later |

## Three sizes of update

The arc's rows fall into three groups. The group an update belongs to is known only after the
reading, which is why the reading comes first.

### 1. The command is the whole update

**The routine pass (row 2).** Renovate ran the equivalent of `uv lock --upgrade` and opened a PR
with the result. It moved 66 of the 159 Python packages. CI ran both tiers, they passed, and the
PR merged as Renovate opened it. Nobody changed a line of SKUEL.

**`vitest` 5 and `jsdom` 31 (row 8).** Two majors of development tools. Each was Renovate's PR,
with `package.json` and `package-lock.json` as its only files. The JS tests passed on each, and
each merged as opened.

These are what the baseline looks like when it is enough. The work around the command was
checking: the lock's diff read, the tests run, the release ages read. Nothing needed building.
This is the common case, and the policy is built to keep it cheap: the weekly lock PR exists so
that small moves arrive often and are merged as they are.

### 2. The command is one line; the reading is the work

**FastHTML 0.15 (row 4).** The command moved one package, and every test passed. But 0.15 changed
a default: an app built without saying otherwise now loads HTMX 4 where it loaded HTMX 2. Nothing
in SKUEL's code changed, so nothing in the diff showed it. It was found by reading the release
notes, and confirmed by comparing what 30 of the app's doors answered before and after: one
differed. The PR is the lock move plus one argument (`htmx4=False`) and a test that fails without
it.

**The Anthropic SDK 2 (row 5).** The command moved one package, and every test passed. The SDK's
notes said every request now carries a new API version and sends the key in a different header.
SKUEL's tests of that adapter replaced the SDK's client with a stand-in, so they could not have
failed. The PR rewrote them to send through the real SDK to a fake server, where they do fail on
the old SDK. Then one real request was sent, because no test reaches the provider. That request
failed twice, on the new SDK and on the old one alike, which showed that the stored key had
stopped working at some earlier time. The update did not cause that. Checking the update is what
found it. With a new key the request passed on the new SDK, and the PR merged after that.

**The Neo4j server image (row 3).** One line in a compose file. The new server stores a new
database in another format, and rows returned without an `ORDER BY` came back in another order.
Two tests failed. They had relied on the old order without saying so, and the fix was in the
tests: the app had never promised that order.

In all three the command took seconds and changed what it was asked to change. In the first two
the time went to question 1 (does SKUEL still do the same thing) and question 2 (would the tests
know). In the third the tests did know, and the time went to finding out whether the app or the
tests were wrong.

### 3. The version is named in many places

**Python 3.14 to 3.15 (row 9).** The baseline is three commands, and they change one tracked
file:

```
uv python install 3.15
uv python pin 3.15      # writes .python-version
uv sync                 # rebuilds .venv on 3.15
```

After them the laptop runs 3.15, and nothing else has moved. Each CI job names the line itself
and does not read `.python-version`, so CI would go on installing 3.14. A PR holding only that
one file would not start CI's Python tests at all: the file is not among the paths that start
them. The production image would still be built on 3.14, and the type checkers and the formatter
would still assume 3.14. Nothing fails. The laptop would test one interpreter while CI tested,
and production ran, another.

The PR that made the move changed 30 files. The places that configure something:

| Place | How many | What it decides |
|---|---|---|
| `.python-version` | 1 | The interpreter uv uses on a laptop |
| `pyproject.toml`: `requires-python`, mypy, Pyright, Ruff, Black | 5 settings | Which releases may run the code, and which line the type checkers and formatters assume |
| `setup-python` steps in the workflows | 11, in four files | The interpreter each CI job installs |
| The mypy job's cache key in `ci.yml` | 1 | That a cache written on the old line is not reused |
| `FROM python:…-slim` in the two Dockerfiles | 3 | The interpreter in the development and production images |
| `uv.lock` | 1 | Its copy of `requires-python`; 738 wheel entries built for 3.14 left it, and no package changed version |

The rest were documents that state the line. ADR-067 § 2 holds this list, so the next move
starts from it. The cache key was on no list before this row; a `git grep` for the old version
found it.

Then the other questions, on the new interpreter:

- **Does SKUEL still do the same thing?** Python's "What's New in Python 3.15" was read against
  the code. One change reached it. 3.15 allows a new form of dict comprehension
  (`{**m for m in ms}`), and Python's own description of such an expression then has an empty
  field where SKUEL's two readers of Python source expected a value. No SKUEL file uses the new
  form, so no test failed for that reason. One reader was caught by the type checker once it was
  set to 3.15. The other was caught by the review. Each got a fix and a test that fails without
  it.
- **Would the tests notice?** CI ran both tiers on 3.15.3: 18333 unit tests and 5690 integration
  tests passed, the same as on 3.14 plus the three new tests. Each job's log was read for the
  interpreter it installed. The integration tier had never been run on 3.15 before.
- **The images.** Both were built on `python:3.15-slim`, and every module of the app was imported
  in each.
- **The pages.** The app was started on 3.15 and opened in a browser at desktop and phone width:
  sign-in, the Tasks page, a form post, a fragment loaded by HTMX, a PathStep page. An interpreter
  move should change no page, and none changed.

No package moved in this update. It is involved because the interpreter is the one piece of
software every other piece runs on, and six kinds of place configure it.

## Why not run the command and see what breaks

Running the command and the tests is the first thing each row does, and for the first group it
is nearly the whole job. It is not enough by itself, for two reasons the arc showed:

- **What breaks loudly is the easy part.** A removed function fails at import and is fixed in
  minutes. A changed default and a changed header both passed the tests SKUEL had. They were
  found by reading, not by running.
- **A green run is only as good as what it ran.** Before believing a pass, each row reads which
  jobs ran, how many tests they collected, and how those numbers compare with `main`'s. A job
  skipped by a path filter also shows green.

## How to tell which size an update is

Before starting, and again after reading the release notes:

- Is it inside the range, or a new major? Inside the range, expect group 1.
- Does SKUEL call this package at a boundary the tests replace with a stand-in (a provider's
  API, the database server, the browser)? Then the tests cannot vouch for it: expect group 2.
- Do the release notes list a changed default? Look for it on purpose: it leaves no line in the
  diff.
- Is the version named anywhere but the lock? `git grep` the old version before trusting a list.
- Is SKUEL's own use of the package real? Row 7 removed packages nothing imported, and row 6
  (a major of a package the app imports and never calls yet) waits for the work that will call
  it: taking it sooner would test an adapter nothing uses.

## Where the rules are

| For | Read |
|---|---|
| The policy: ranges, ceilings, the waiting period, the monthly session, Renovate | [ADR-067](../decisions/ADR-067-dependency-upgrade-policy.md) |
| The uv commands | [uv guide](UV_GUIDE.md) |
| What each row of the December 2026 catch-up did and measured | [the ledger](../roadmap/dependency-catch-up.md) |
| How a PR is reviewed and merged | [PR workflow](../development/PR_WORKFLOW.md) |
| What is behind today | `./dev deps` (Python), `npm outdated` (JS) |
