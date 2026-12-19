---
title: "ADR-067: Dependency upgrade policy (the lock is the pin, a range names the major)"
updated: 2026-12-19
status: current
category: decisions
tags: [adr, decisions, dependencies, uv, python, javascript, npm, node, tooling, maintenance]
related: [ADR-044, ADR-049, ADR-063]
---

# ADR-067: Dependency upgrade policy (the lock is the pin, a range names the major)

**Status:** Accepted

**Date:** 2026-06-05 (amended 2026-12-19 — §§ 1, 2: the line in use is 3.15, `requires-python` moves with the line, and § 2 lists every place the line is named; § 3: `huggingface-hub` is held below 2 until the BGE embeddings work; § 3b: `python-frontmatter` removed; 2026-12-18 — §§ 1, 3, 4 rewritten and §§ 3b, 5a, 5b added on Mike's rulings of that day: every runtime package is capped below its next major, floors are no longer raised with the lock, the session is monthly, a release waits a week, the driver moves inside its 5 line, uv is named; 2026-12-05 — § 3a: `./dev quality` checks the server pin against Docker Hub, replacing the manual command, and a table records which server answers where; § 3 states what the driver is verified against; 2026-08-05 — Renovate now live, § 5 + drawbacks updated, § 4 CI-coverage corrected: CI runs integration tests since #701; 2026-08-03 — § 6 added, § 5 corrected)

**Decision Type:** ✅ Pattern/Practice

**Related ADRs:**
- Related to: ADR-044 (Neo4j is a committed choice — explains the neo4j driver pin rationale),
  ADR-049 (HuggingFace embeddings), ADR-063 (LLM/embedding SDK ports).

---

## Context

SKUEL's core philosophy is **"One Path Forward — latest stable"** (see `CLAUDE.md`). That
principle was stated but never *operationalized* for dependencies:

- There was no recorded policy for which Python branch we target or how/when we bump packages.
- There was no single command to see what is outdated — checking meant remembering the raw `uv`
  invocation.
- The only versioning rule that existed was an inline comment pinning the neo4j driver. The
  rationale for the deepgram cap lived nowhere.
- CI ran **unit tests only** at the time (the integration tier was added later — 2026-07-18, #701), so
  a careless bump could pass CI and break only at runtime against a real database. That is why upgrades
  need a *local* verification ritual, written down (§ 4).

This ADR records the policy and the structure that enforces it.

**Amended 2026-12-18.** Six months of the first policy showed what it did not hold. The pinning
worked: the lock is exact and nothing was known vulnerable. The moving did not. Renovate's last
merged PR was #1076 on 2026-08-21; five of its PRs then sat open at a limit of five, so it opened
nothing more, and the real updates were made by hand. Its weekly lock PR could not be merged as
opened, for two reasons: it did not raise the floors § 1 then required, and with open floors it
carried every major at once (on 2026-12-18 it would have moved 72 packages, nine of them across a
major). Its own dashboard showed an available update for none of the 52 Python packages it listed,
because `anthropic>=1.0.0` is already satisfied by 2.x. And uv itself was named nowhere. Mike ruled
on the remedies the same day; §§ 1, 3, 3b, 4, 5a and 5b are those rulings.

---

## Decision

### 1. The lock is the pin; a range names the major

- **What runs is `uv.lock`.** It holds one exact version of every package, direct and indirect
  (159 on 2026-12-18), with a checksum of each file. CI (`uv sync --frozen`) and the production
  image install from it and nothing else, and it changes only through a PR. uv's documentation:
  "uv will not consider lockfiles outdated when new versions of packages are released — the lockfile
  needs to be explicitly updated if you want to upgrade dependencies." Writing `==` in
  `pyproject.toml` as well would repeat the lock for the packages SKUEL names and still leave every
  indirect one to the lock.
- **A runtime line in `pyproject.toml` is a floor and a ceiling below the next major:**
  `openai>=3.37.0,<4`. uv's documentation: "if the project defines an upper bound for a package then
  an upgrade will not go beyond that version." So neither `uv lock --upgrade` nor Renovate's lock PR
  can cross a major. **The PR that takes a major lifts its ceiling**, and is that major's own PR. A
  new runtime package is added with its ceiling (`uv add 'name>=X,<Y'`; a bare `uv add` writes only
  the floor).
- **The floor is not raised when the lock moves** (ruled 2026-12-18; until then every floor named
  the locked version). That rule is why a Renovate lock PR could never be merged as opened: it does
  not edit the floors, so each pass was rebuilt by hand (#1598 superseded #1141 for that reason).
  `uv.lock` and `./dev deps` say what runs. Raise a floor only when SKUEL comes to need something a
  later release added or fixed.
- **On a 0.x package the ceiling's place is read from its release history** (PyPI, 2026-12-18). A
  ceiling at the middle number makes every such release wait for its own PR, which is right only
  where the middle number is a line of its own:

  | Package | Ceiling | What its history shows |
  |---|---|---|
  | `python-fasthtml` | `<0.16` (the middle number) | Each middle number is a line with its own patch releases (0.14.0 to 0.14.31; 0.15.0 to 0.15.5 by 2026-12-15). It is the framework, `typings/` is held to the installed version, 0.14.12 to 0.14.14 already needed a fix here (#1601), and 0.15.0 moved the HTMX in FastHTML's default page headers from 2 to 4. SKUEL builds its app with `htmx4=False`, so those headers stay on HTMX 2. What they should load at all is an open question, recorded in [the catch-up ledger](../roadmap/dependency-catch-up.md) under row 4. |
  | `httpx` | `<0.29` (the middle number) | Each middle number is a line with its own patch releases, about one a year; 0.29.0 (2026-11-26) is the first release in two years. |
  | `uvicorn` | `<1` | The middle number is its ordinary release: ten between 0.49 (2026-06-03) and 0.58 (2026-12-16), and no earlier line is patched. |
  | `prometheus-client` | `<1` | A middle-number release every three to five months is its ordinary release (0.24 in January 2026 to 0.27 in December). |

- **No ceiling, on purpose.** Each of these says so beside its line in `pyproject.toml`, and each
  moves with the lock, first number included:
  - packages numbered by date: `tzdata`, `structlog`;
  - `cryptography`: its first number rises several times a year (42 to 51 between January 2024 and
    December 2026), and a security library should move;
  - `weasyprint`: its first number rises with every feature release (64 to 70 between January 2025
    and September 2026), so it marks no major;
  - the three staged packages (§ 3b);
  - the whole development group: a bad development tool fails in CI, never in production.
- **Python: 3.15 is the line in use** (since 2026-12-19, at 3.15.3: row 9 of
  [the ledger](../roadmap/dependency-catch-up.md)). A new line is one hand-written PR over every
  place § 2 lists. Renovate's own PR for it moves three of those places and leaves
  `.python-version` alone, so its CI runs on the old line and tests nothing on the new one (#1599);
  it waits for a tick (§ 5a). Alpha, beta and freethreaded builds are never the target.
- **The runtime floor is the line in use.** `requires-python` moves with `.python-version`, for two
  reasons. Once the line moves nothing runs the code on the one before: every `setup-python` step
  and both images name the new line. And the lint and format targets are a floor by their own
  documentation: Ruff's `target-version` is "the minimum Python version to target" ("to represent
  supporting Python >=3.12 … specify `target-version = "py312"`"), and Black's is the "Python
  versions that should be supported by Black's output. You should include all versions that your
  code supports." A floor below the line would claim a release nothing tests, and hold both
  targets to it.

### 2. The version target lives in one place per concern

| Concern | Where | Value |
|---|---|---|
| Runtime floor | `pyproject.toml` `requires-python` (and `uv.lock`'s copy, which `uv lock` writes from it) | `>=3.15,<4.0` |
| Type checking | `[tool.mypy]` `python_version`, `[tool.pyright]` `pythonVersion`; the mypy job's incremental-cache key in `../.github/workflows/ci.yml` (`mypy-…-py3.15-…`) | `3.15` |
| Interpreter pin | `.python-version` | `3.15` |
| **Interpreter patch release** | every `setup-python` step in `../.github/workflows/` (eleven: eight in `ci.yml`, one each in `composed-test-run.yml`, `mypy-suppressions.yml` and `weekly-janitor.yml`; each `python-version: '3.15'` with `check-latest: true`); `uv python upgrade 3.15` on a laptop | the newest `3.15.x` — named nowhere, see below |
| Container base | `Dockerfile`, `Dockerfile.production` (both stages) | `python:3.15-slim` |
| **Lint/format syntax target** | `[tool.ruff]` / `[tool.black]` `target-version` | both **`py315`** (TC002/TC003 permanently ignored; UP037 live since the 2026-09-16 sweep — see Deferred) |
| **uv** | the `version:` of every `setup-uv` step in `../.github/workflows/` (twelve) and the image tag in `Dockerfile` and `Dockerfile.production` | one exact release, the same in all fourteen (`tests/unit/test_uv_version_pin.py`) — see below |
| **Node runtime** | **Two** `setup-node` pins that must move together — the `js_tests` and `css_freshness` jobs of `../.github/workflows/ci.yml` — plus `app/package.json` `engines.node`, `app/.nvmrc`, and `app/.npmrc` (`engine-strict=true`) for local dev | `^24.15.0` (Node 24 LTS Krypton, at jsdom's floor, the same for jsdom 30 and 31; `.nvmrc` = `24`, enforced by engine-strict) — jsdom 31 and undici 8.x run on it (§ 6c) |

Prose that names the line (`CLAUDE.md`, the READMEs, guides, skills, the description of the Python
rule in `renovate.json`) moves with it in the same PR; it configures nothing. The vault agent's
`requires-python = ">=3.14"` (`agent/skuel_vault_agent.py`) is not the line: it is the floor of a
program that runs on the user's machine, and it moves when the agent needs a newer release.

**The patch release is the newest one, everywhere.** `3.15` names a line, not a release, and two
places can quietly sit on different releases of it. In CI, `setup-python` with its default
(`check-latest: false`) takes whichever release of the line is cached on the job's runner image;
while GitHub rolls a new image out, the jobs of one run land on two releases, and a test that
depends on a CPython fix passes on one run and fails on the next (measured 2026-12-18: images
`20261111` and `20261207` held 3.14.10 and 3.14.11, and `date.fromisoformat('20260304T1')` is a day
on the first and a `ValueError` on the second). So every `setup-python` step sets
`check-latest: true`: each job resolves the newest release of the line, at the cost of a download
while an image lags; and each job's `.venv` cache is keyed by the release that step resolved (its
`python-version` output), because a `.venv` is linked to one interpreter and uv discards one
restored for another. On a laptop the interpreter is uv's, and it moves only when asked:
`uv self update`, then `uv python upgrade 3.15` (the project's `.venv` follows it). When the line
itself moves, `uv python install 3.15`, then `uv sync`: uv removes a `.venv` built on another
interpreter and builds it again. A local run that is green on an older patch release than CI's
proves less than it looks. No exact patch release is pinned: that would be a pin to maintain, for a
line whose patch releases are fixes.

**uv is named, at one exact release, in every place that installs it.** Without a `version:` the
`setup-uv` action "installs the latest version of uv", and `ghcr.io/astral-sh/uv:latest` does the
same on every image build, so CI ran a uv released the day before (the class of surprise the patch
release was, above). uv's Docker guide: "it is best practice to pin to a specific uv version". The
form was chosen from what the tools document:

- **Per step, not `required-version`.** `setup-uv` can read `required-version` from a
  `pyproject.toml` (with `working-directory: app`, since it looks in the repository root by
  default), which would be one place and not twelve. But `required-version` binds every uv that
  opens the project: uv refuses to run when it does not meet it (measured: "Required uv version
  `==0.13.17` does not match the running version `0.14.0`"), so an exact value would break the
  laptop on each `uv self update` until the pin moved. And Renovate's documentation lists
  the `version` input of `astral-sh/setup-uv` among the inputs its `github-actions` manager reads,
  and `COPY --from` images for its `dockerfile` manager; it does not state that the `pep621` manager
  reads `required-version`.
- **Renovate moves all fourteen as one PR** (the `uv` group in `renovate.json`), and
  `tests/unit/test_uv_version_pin.py` fails when a place floats or is left behind.
- **The laptop's uv is moved by hand** (`uv self update`) and should be at or above the named
  release: CI reads the lock the laptop wrote.

### 3. Intentional caps (a ceiling held for a stated reason)

Every runtime package has a ceiling (§ 1). Three are held for a reason of their own. Lifting
either of the first two is a migration, not the next major's ordinary PR; the third waits for the
work that will call the package:

- **`neo4j>=5.26.0,<6`** — the driver stays on its 5 line (ADR-044: Neo4j is a committed
  architectural choice, not a swappable adapter). Its version does **not** track the server's: the
  server runs the calendar line (see § 3a) while a 5.x driver is kept forward-compatible with
  2026.x servers by the Bolt protocol. Verified where it runs: the integration suite runs the locked
  driver against the pinned image, and daily use runs it against the live graph; each negotiates
  Bolt 5.8 with driver 5.28.8 (read 2026-12-18; 5.26.0 negotiated 5.7; `./dev neo4j-identity`
  prints it). **Inside 5 the driver moves with the lock** (ruled
  2026-12-18). Until then it was `==5.26.0` with Renovate switched off for it, so nothing proposed a
  release in two years (5.26.0 is from 2024-11-01). The integration tier is the test of a move. The
  floor rises only if SKUEL comes to need something a later 5.x fixed. Moving to the 6.x driver is a
  deliberate migration with its own ADR. **Horizon:** the 5.x driver calls
  `asyncio.iscoroutinefunction` (eight call sites in 5.28.8), which Python 3.16 removes — the 5 line
  cannot outlive the interpreter's move to 3.16 (the `filterwarnings` entry in `pyproject.toml`
  silences that deprecation in the test run and points back here).
- **`deepgram-sdk>=4.8.1,<5.0.0`** — 5.x+ is a breaking SDK rewrite. 4.8.1 (2025-08-02) is the last
  4.x release, so the cap is not an open-ended hold: it ends with a planned migration to the current
  major, a row on [the ledger](../roadmap/dependency-catch-up.md). SKUEL's use is one client call in
  `adapters/external/deepgram/adapter.py` and two exception classes in
  `core/utils/exception_types.py`.

- **`huggingface-hub>=1.28.0,<2`** — held until the BGE-M3 embeddings work starts (ruled by Mike,
  2026-12-19: the package is not needed now, and BGE embeddings are wanted). Its one user is
  `HuggingFaceEmbeddingAdapter`, staged code (ADR-068): `create_embedding_client()` returns the
  OpenAI adapter, and only tests build the Hugging Face one. Major 2 replaces the SDK's HTTP
  library, and § 4 asks one real embedding call of a provider SDK major. Taken now, that call would
  prove an adapter nothing uses, and it would be made again when the swap comes. So the major is
  taken at the start of ADR-083's Arc 3 (the embeddings switcher and cutover), as that arc's first
  PR. The adapter, the `EmbeddingClientOperations` port, `EmbeddingGeometry.DIMENSION` and the
  one swap point are kept in working order until then: the adapter's unit tests run in every CI
  run, on the locked 1.x.

All three are lines on Renovate's dashboard like any other major (§ 5a).

### 3a. Neo4j **server** version policy — latest calendar monthly, hotfix-tracked

The server image SKUEL starts (every integration container and the local sandbox) tracks Neo4j's
**calendar-versioned line** (`YYYY.MM.patch`), pinned to the **latest monthly release** with a
published image. The tag is named once, on the `image:` line of the `neo4j` service in
`infrastructure/docker-compose.yml`; this ADR quotes no copy of it. The live graph is not this image:
it is AuraDB, which Neo4j runs and upgrades (the table below).

**Which server answers where.** `./dev neo4j-identity` (`scripts/neo4j_server_identity.py`) makes
every read the third column names, against the graph `NEO4J_URI` names; on AuraDB the kernel is a
label and the plan names the engine that ran.

| Server | Who starts and upgrades it | What it reports, by which read | Edition | Default Cypher language |
|---|---|---|---|---|
| **The live graph** (AuraDB Free) | Neo4j: Aura runs it and upgrades it on its own schedule; no pin of ours applies | Read 2026-12-05: `dbms.components()` kernel `5.27-aura` (a label), Cypher `5`, `25`; the root of `EXPLAIN`: planner and runtime `2026.11.0` — one monthly ahead of the newest published image; server agent `Neo4j/5.27-aura`, Bolt 5.7 with driver 5.26.0 (Bolt 5.8 with 5.28.8, read 2026-12-18; the other reads were the same that day) | enterprise | `CYPHER 25` (`SHOW DATABASES`, read 2026-12-05) |
| **The integration containers** | The test session starts each (the shared container, a module's scratch one, the app fixture's, the APOC lockdown's) from the pin; bumping the pin upgrades them | Kernel, planner and runtime all the pin's version — `test_apoc_canary`'s version canary and `tests/integration/test_neo4j_server_identity.py` assert it | community | `CYPHER 25` (the image's default; the containers set none) |
| **The local sandbox** (`skuel-neo4j`) | A developer, by hand (`./dev up-neo4j`); stopped and opt-in. It starts the pin, and its store migrates forward on the first start of a newer one, with no way back | The pin's version, by the same reads | community | `CYPHER 5` for the databases it creates (compose sets `NEO4J_db_query_default__language`) |
| **The driver** (`neo4j>=5.26.0,<6`; `uv.lock` holds the release) | `pyproject.toml` holds it below 6; inside 5 it moves with the lock (§ 3, § 4) | `neo4j.__version__`; the Bolt version each server negotiates — 5.8 with driver 5.28.8, on the live graph and on the pinned image | — | — (a statement runs in its database's default unless it opens with `CYPHER 5` or `CYPHER 25`) |

- **Track the latest monthly, don't soak.** Neo4j hotfixes each monthly release **only until the next
  monthly ships** — e.g. `2026.04.0` stopped receiving fixes the moment `2026.05` released. So on this
  line "wait until it's proven stable for a cycle" is self-defeating: by the time a monthly has soaked,
  it is already EOL for hotfixes. The supported posture is to run the **current** monthly and take its
  `.1`/`.2` hotfixes as they land. (Reversing this trade — trading newest features for a long, no-
  treadmill support window — is what the 5.26 **LTS** is for; adopting it would be a separate ADR and a
  store *downgrade*.)
- **"Latest monthly" = latest with a published Docker image.** We pin Docker *images*, and the
  official `library/neo4j` image lags Neo4j's release notes / deployment center by days. A monthly that
  is announced but whose `neo4j:<tag>` image is not yet on Docker Hub is **not** pinnable — pinning it
  would break `docker compose pull` and CI testcontainers. So "current monthly" means the newest one
  whose image is actually pullable; bump when the image lands, not when the release notes drop.
- **Bump cadence ≈ monthly, always deliberate — and since 2026-08-28, PROPOSED by Renovate.** The
  `docker-compose` manager is enabled for `infrastructure/docker-compose.yml` only (§ 5 — scoped by a
  package rule that disables `app/**`, because `managerFilePatterns` is additive to the manager's
  defaults and cannot exclude a file), so when a new
  monthly's image publishes Renovate opens the bump PR; a human merges it after CI's integration job has
  run the proposed image. Pin **exactly** — never a floating `latest`/major/minor tag — so every
  environment is reproducible; the bump is a reviewed PR, not an auto-pull. The treadmill lapsed for a
  month before this (pinned `2026.06.0` while `2026.07.1` had been published since 2026-08-25) because
  nothing watched it — a prose obligation is not a trigger, and an unmerged proposal is not one either.
- **A bump's first failures are read as row order.** A monthly can change what a new database is
  without marking anything breaking, and every integration container is a new database. From
  `2026.11.0` the server creates one in the block store format (read in the container:
  `block-block-1.1`, where `2026.10.2` gave `record-aligned-1.1`; the release notes name the new
  default for Community). Rows a statement asks for in no order then come back in another order, and
  not the same one on every run. A test that passes on the old image and fails on the new one is
  checked for that first: it relied on an order nothing asked for.
- **The trigger: `./dev quality` fails once the pin has lapsed.** `scripts/neo4j_pin_check.py` reads
  every exact calendar tag Docker Hub lists for `library/neo4j` (`YYYY.MM.N` only — a floating
  `2026.10` or a suffixed tag is never a candidate) and fails once a tag newer than the pin has been
  published for more than **14 days** — the grace, its `GRACE` constant. Inside the grace it passes and
  prints the newest tag and its age. If Docker Hub does not answer it prints "could not measure" with
  the reason and passes; if Docker Hub answers with no exact calendar tag, or without the pin's own, it
  fails — a read that finds nothing is broken, not green. It is local only
  (`DELIBERATELY_LOCAL_ONLY` in `tests/unit/scripts/test_quality_ci_parity.py`): a lapse is a fact about
  the date, not about a pull request's diff, and in CI it would block unrelated merges. `./dev deps`
  prints the same line under its list. Docker Hub reports when a tag was last pushed, not when it
  was first, so a tag rebuilt after its release reads younger than it is: the check can fail late,
  never early.
- **Upgrades are forward and in-place.** Neo4j auto-migrates the store forward, so `2026.06.0` → a
  later monthly is: back up → bump the pin → restart → run integration.
- **Downgrades are not supported** — a store written by a newer server will not open on an older one.
  Rolling back means restoring the pre-upgrade backup, not just re-pinning the old tag.
- **Where the tag lives — ONE place:** `infrastructure/docker-compose.yml`. The integration
  testcontainers do not mirror it: `scripts/neo4j_pin.py` YAML-parses the compose pin (the one
  reader). The integration tests read it through `tests/integration/_neo4j_pin.py` — `conftest.py` and
  the APOC-lockdown suite both start that image, and the `test_apoc_canary` version canary asserts the
  running server reports exactly that version — and the pin check and `./dev neo4j-identity` read it
  too (production runs no Neo4j service — it talks to AuraDB). A floating tag fails the pin reader
  loudly, so "exact tag" is enforced, not requested. Before the 2026-08-28 bump the mirror had drifted
  with the primary for a month.
- **Driver ↔ server:** kept decoupled on purpose (see § 3). A 5.x driver is Bolt-forward-
  compatible with the `2026.x` server; they need not share a version.

Every line in `pyproject.toml` that departs from § 1's rule says why beside it: a ceiling at the
middle number, no ceiling, an intentional cap, a staged package. A ceiling with no comment is the
rule itself.

### 3b. Staged packages (declared, imported by nothing)

Two runtime packages are imported by no SKUEL file. Mike ruled on 2026-12-18 that they are staged
work and stay. They carry **no ceiling**: nothing here can break on a major of a package nothing
calls, and the work should start on the current major when it starts.

| Package | What it waits for |
|---|---|
| `stripe` | Webhook signature verification for the Stripe to Firefly revenue sync (ADR-051; the `STRIPE_WEBHOOK_SECRET` credential exists, the import does not) |
| `rdflib` | Future RDF/OWL tooling (Mike, 2026-12-18). The semantic relationship layer is RDF-inspired, and its roadmap rules out *full* RDF/OWL tooling as a goal, not any ([`semantic-relationship-layer.md`](../roadmap/semantic-relationship-layer.md) § Non-goals). |

A staged package that gets its first import takes a ceiling in the same PR.

**Two were removed on 2026-12-18**, once their history was traced (all five were declared in the
repository's first commit, and no commit imports any of them):

- `psutil`: its purpose was deleted. The one trace is `PerformanceOptimizationService`, which
  returned fixed memory and CPU figures with the note "would use psutil in production" and was
  deleted in #1572. pytest-xdist reads psutil when it is present; without it the unit tier
  starts the same number of workers (`scripts/run_tests.py`).
- `python-slugify`: no purpose is recorded anywhere. uid slugs are
  `core/utils/uid_grammar.slugify`. What the package does that this function does not is
  transliterate text in other scripts, where `slugify` drops it; that is a reason to add it back
  with the work that needs it, not to carry it.

**`python-frontmatter` was removed on 2026-12-19.** Mike left the question to a review, with
the decision to be made if the answer was clear. It was:

- It cannot do what it was kept for. ADR-070 named it for edits that preserve "frontmatter
  structure during body mutation". Measured on 1.3.0: load a note, change one line of its body,
  write it back, and the frontmatter comes out re-serialized: keys sorted, comments gone, a flow
  list (`[b, a]`) turned into a block list, quotes dropped.
- The need is met without it. The vault writer edits task lines in place, byte for byte, and
  never rewrites a note's frontmatter (ADR-070 Decision 4). Every frontmatter read goes through
  `core/utils/frontmatter.py`, which tells a note with no fence from one whose YAML is broken.
- The one later use ADR-070 names, merge-in-place frontmatter edits for a SKUEL-side editor of
  curriculum, is a decision ADR-091 has since made the other way: the app authors no curriculum.

Like the two above, it was declared in the first commit and imported by none. Work that comes to
write frontmatter chooses its library then, against "as written".

### 4. The monthly session

**Once a month, when the Neo4j pin check turns `./dev quality` red** (§ 3a: a newer monthly image
has been published for 14 days). That alarm already exists and already forces a dependency PR each
month; the rest rides on it (ruled 2026-12-18). In that session, in this order:

```
1. The Neo4j server bump     merge Renovate's PR for the image (CI's integration job ran it)
2. Renovate's lock PR        "chore(deps): lock file maintenance". If it is behind main, tick its
                             rebase box and wait for CI. Green: merge it as opened. Nothing in
                             pyproject.toml needs editing.
3. At most one waiting major tick it on the Dependency Dashboard (issue #947). Its PR lifts the
                             ceiling and carries the work the major needs.
4. Exemptions                remove any `exclude-newer-package` line (pyproject.toml) whose release
                             is now a week old, then `uv lock`; remove any
                             `min-release-age-exclude[]` line (.npmrc) the same way, then
                             `npm install` (§ 5b)
```

`./dev deps` shows the state before and after: each direct package, what is locked, and the newest
release at least a week old, whatever the range allows, so a waiting major stays visible there.

**What CI does not cover.** No suite makes a real call to a provider (CI holds no provider key). A
major of a provider SDK (`anthropic`, `openai`, `huggingface-hub`, `deepgram-sdk`, `resend`) needs
one real call in FULL tier before its PR merges. That is why majors come one at a time.

**The same pass by hand**, when Renovate's PR is missing or cannot be used:

```
1. ./dev deps                 # what is behind
2. uv lock --upgrade          # the newest each range allows, at least a week old
3. uv sync
4. TZ=UTC uv run python -c "import asyncio; from scripts.dev.bootstrap import bootstrap_skuel; asyncio.run(bootstrap_skuel())"
                              # boot smoke test — COMPOSES the app (services + every @rt handler);
                              # `import main` alone registers nothing (main() is __main__-guarded).
                              # TZ=UTC: the driver refuses a process whose clock is not pinned
                              # (ADR-089), and a bare `python -c` pins nothing
5. ./dev quality
6. ./dev test-integration     # LOCAL Docker Neo4j — the suite CI's integration_tests job runs
```

CI runs the unit and integration tiers on any lockfile change (the `py` path filter carries
`uv.lock`), so a Renovate PR is tested there; steps 4 to 6 are for a pass made on the laptop. The
JS half is § 6d. Renovate's lock PR carries it only when its `renovate/artifacts` check passed:
from 2026-09-15 it failed on every run (§ 6f), and a lock PR with that check red moved `uv.lock`
alone, so the JS half is then done by hand.

### 5. Automation: Renovate is LIVE — it opens update PRs; scheduled audits cover vulnerabilities

> **Updated 2026-08-05.** Renovate is now running. History: this section once asserted Renovate
> opened PRs; a **2026-08-03** correction found the automation had never actually run (`renovate.json`
> was config for an app nobody had installed); on **2026-08-05** the Mend-hosted Renovate GitHub App
> was installed and un-silenced, and it now opens PRs. Dependency freshness is no longer a purely
> manual responsibility.

`renovate.json` describes PR-only updates for human review (no auto-merge). Its settings are § 5a;
the history of how it came to run follows. As of **2026-08-05** it is operating:

- The **Mend-hosted Renovate App** is installed (plan: Community/Free, Renovate v44.12.0). Run logs
  live at the Mend developer portal (`developer.mend.io/github/linguistic76/skuel`), not in the repo.
- It first defaulted to **Silent mode** — a *Mend-portal* setting, **not** in `renovate.json`, that
  computes updates but pushes nothing to GitHub, staging them in the portal for manual "Create/Rebase."
  That is why a first repo-side check still saw 0 PRs and no Dependency Dashboard. Silent was turned
  **off** the same day.
- With Silent off, the first run opened grouped PRs (**#942–#946**) and the **Dependency Dashboard**
  issue (**#947**) — the `:dependencyDashboard` artifact whose earlier absence had been the decisive
  proof the app had never run.

So Renovate now watches for stale dependencies and proposes bumps as reviewable PRs. It sits alongside
a **vulnerability** layer, which reports *published CVEs* rather than staleness:

| Signal | Covers | Automated? | Trigger |
|---|---|---|---|
| Renovate PRs | **both** ecosystems — **freshness** | ✅ yes | Mend App schedule; PR-only, no auto-merge — **live 2026-08-05** |
| Renovate PRs — Neo4j **server** image | the calendar-monthly treadmill (§ 3a) | ✅ yes | `docker-compose` manager, scoped to `infrastructure/docker-compose.yml` by a package rule disabling `app/**` — **since 2026-08-28**; the approval rule for majors names the `pep621` and `npm` managers, so it does not catch the docker `neo4j` image |
| `dependency-audit.yml` | **both** ecosystems — CVEs | ✅ yes | **daily cron**, independent of any diff — added 2026-08-03 |
| `dep_audit` CI job (required) | **both** ecosystems — CVEs | ✅ yes | **diff-triggered** — the `py`/`audit` path filters (the `audit` filter carries the JS lockfile) |
| `./dev quality` check 8 / `./dev audit-deps` | **both** ecosystems — CVEs | local | the same script as both jobs above — one path |

All three CVE rows run **one script** — `scripts/audit_dependencies.sh`, osv-scanner over `uv.lock`
and `package-lock.json` (consolidated 2026-08-07; pip-audit and the direct `npm audit` call retired —
see § 6e and `/docs/roadmap/done/dependency-scanner-consolidation.md` for the measured migration). The
scheduled audit still earns its place: it catches what Renovate does not — a CVE published against a
lockfile nobody touched. The `dep_audit` job is diff-gated, so no diff means it never fires. That is
exactly how `undici` 7.28.0 sat vulnerable until a manual `./dev quality` caught it (PR #929). The
scheduled job is **advisory** — a cron run has no PR to gate; the PR-side gate is `dep_audit`.

`npm` is in `enabledManagers` as of **2026-08-05** (#941), so `package.json` / `package-lock.json` are
now extracted; without it the Renovate docs' allowlist semantics (only the listed managers run) would
have left the JS tree unmanaged. (Was open decision 2 in
[`/docs/roadmap/done/js-dependency-surface.md`](../roadmap/done/js-dependency-surface.md); now resolved.)

### 5a. What Renovate is set to do (2026-12-18)

Every setting below is in `../renovate.json`, validated with Renovate's own
`renovate-config-validator --strict` (45.41.3). The quoted words are Renovate's documentation.

| Setting | Value | Why |
|---|---|---|
| `prConcurrentLimit` | `0` ("0 means no limit") | It was 5. Five PRs nobody merged filled it, and Renovate opened nothing for months. A list that is too long can be seen; silence cannot. |
| `rangeStrategy` for `pep621` | `replace` ("Replace the range with a newer one if the new version falls outside it, and update nothing otherwise") | In-range Python moves belong to the lock PR. `bump` would raise the floor on every release, which § 1 ended. |
| `dependencyDashboardApproval` on `major`, for `pep621` and `npm` | `true` | A waiting major is a line on issue #947 until it is ticked, not an open PR running CI. Scoped to the two package managers so the Neo4j image's change of year is not held as a "major". |
| the same, by name, for `python-fasthtml` and `httpx` on `minor` | `true` | Their ceiling is at the middle number (§ 1), which Renovate would class as a minor update and put in the minor/patch group. |
| the same for `python` on `minor` | `true` | The Python line is a hand-written PR (§ 1). Renovate reopened its own (#1853) a minute after #1599 was closed. |
| `rebaseWhen` | `conflicted` ("Renovate will rebase only if the branch is conflicted") | The default, `auto`, becomes `behind-base-branch` where the repository requires branches to be up to date, and `main`'s ruleset does. So every push to `main` rebuilt every open Renovate PR: about 640 CI runs in the 30 days to 2026-12-18, against 144 on `main`. **Consequence:** a Renovate PR that is behind `main` is brought up by ticking its rebase box, at the moment someone means to merge it. |
| `lockFileMaintenance.schedule` | weekly, unchanged | The session that merges it is monthly, on a day the Neo4j check picks. A weekly rebuild means the PR it finds is at most a week old with a CI run on it, for about four runs a month. |
| `minimumReleaseAge` for `pypi` and `npm` | `7 days` | The waiting period, § 5b. |
| the `uv` group | both of uv's names | § 2: fourteen places, one PR. |
| the `neo4j` / `deepgram-sdk` rule (`enabled: false`) | deleted | Their ranges and the approval rule hold them as they hold every major, and they are now visible on the dashboard. The Neo4j **server** image rule is unchanged. |

**Read off its first runs after this change (2026-12-18)**, because Renovate's documentation does
not state them; [the ledger](../roadmap/dependency-catch-up.md) has the full record:

- `replace` on a `pep621` range writes a new floor and a new ceiling of the same width
  (`>=0.28.1,<0.29` becomes `>=0.29,<0.30`).
- The named rule holds a new middle number of `python-fasthtml` and `httpx` behind a tick.
- A branch is not always left alone when `main` moves. After #1854 the lock PR was left, even
  though `main`'s ranges had changed under it, and after #1857 every branch was. After #1858 the
  lock PR and both JS PRs were rebuilt within two minutes, with no box ticked and no conflict;
  the one PR that holds no `package-lock.json` change was left. After #1141 (`uv.lock` only)
  nothing was rebuilt. The two merges followed by a rebuild each changed a file Renovate reads
  for versions other than a lockfile; the two that were not changed none. The reason is in
  Mend's log and was not read. Until it is: a Renovate PR's head may move when `main` does, so
  run its review on the head that is about to merge.
- The uv Renovate runs accepts the duration in `exclude-newer`: its rebuilt lock held nothing
  younger than a week and crossed no ceiling.
- **Approval is asked only before a branch is created.** An update whose branch already exists is
  opened as a PR again, however often the PR is closed (#1599, #1853, #1856). Close a Renovate PR
  with its branch (`gh pr close <n> --delete-branch`).

### 5b. The waiting period: a release is a week old before it enters either lock

Ruled 2026-12-18. A provider SDK ships every few days, and a release taken on its first day is the
one most likely to be bad or tampered with. Three settings, one week:

- **uv:** `exclude-newer = "7 days"` under `[tool.uv]` in `pyproject.toml`. Whenever uv rewrites the
  lock it takes only files that have been on the index for a week.
- **Renovate:** `minimumReleaseAge: "7 days"` for the `pypi` and `npm` datasources, which holds its
  own proposals the same way. uv's Renovate guide asks for the pair, "to avoid ending up with pull
  requests where uv would not be able to lock the dependencies". It is not set globally: Renovate
  reads no release date from `ghcr.io`, and by default a release with no date is never stable, which
  would hold the uv image for good.
- **npm:** `min-release-age=7` in `app/.npmrc`. npm's description: "npm will build the npm tree
  such that only versions that were available more than the given number of days ago will be
  installed." Renovate's `minimumReleaseAge` holds only the releases it proposes by name; what npm
  picks when `package-lock.json` is rebuilt (Renovate's lock maintenance "delegates to the package
  manager", and a hand-run `npm update` is npm alone) is held by npm itself, as uv holds the
  Python lock.

Measured on uv 0.14.0, 2026-12-18, before it went in:

1. **It moved nothing.** `uv lock` with the window on left all 159 (name, version) pairs as they
   were; the youngest file in the lock was 14 days old.
2. **`uv lock --check` does not go red by the calendar.** The lock records the length of the window
   (`exclude-newer-span = "P7D"` under `[options]`), not a date. Run with the clock set 1, 10, 45 and
   400 days ahead, the check passed each time. A lock that already holds a release younger than the
   window also passes, and `uv lock` leaves it where it is.
3. **It holds what it should.** `uv lock --upgrade-package openai` took 3.66.0, not that day's
   3.73.0, and asking for `openai==3.73.0` failed with a message naming the window.
4. **`./dev deps` is inside the window too.** "latest" there is the newest release at least a week
   old. Do not lift the window on the command line to see further: `uv tree` locks before it prints,
   and `--exclude-newer` on it rewrote `uv.lock`.

Measured on npm 11.21.3, 2026-12-18, before it went in:

1. **It moved nothing by being set.** `npm install --package-lock-only` with the window on left
   `package-lock.json` byte for byte as it was.
2. **`npm ci` is not affected**, also when the lock holds a release younger than the window (that
   day's lock held vite 8.4.4, three days old).
3. **It holds what it should.** `npm update` took nothing younger than a week: the youngest of the
   80 releases it brought in was eight days old, and `frappe-gantt` stayed at 1.2.2 because 1.3.0
   and 1.4.1 were six days and one day old.
4. **Unlike `uv lock`, `npm update` moves a young release that is already locked back.** With
   the window on and no exemption it took vite from 8.4.4 to 8.4.2, undoing a security fix three
   days old (#1844). uv leaves such a release where it is (measurement 2 above).
5. **npm 12, which Renovate runs, writes the same lock**: `npm update` byte for byte, and a
   rebuild from no lock the same 157 (name, version) pairs.

**Letting a security fix through, Python.** Add one line under `[tool.uv]`, upgrade the package, and take
the line out later:

```
exclude-newer-package = { openai = false }     # in pyproject.toml, then:
uv lock --upgrade-package openai
```

- Write it in `pyproject.toml`, **not** as `--exclude-newer-package` on the command line. The lock
  records the exemption, and with the flag form the next plain `uv lock --check` fails ("Exclude-newer
  override removed for package"). That check is in `./dev quality`, the required `dep_audit` job and
  the daily audit.
- Remove the line once the release is a week old (the monthly session's step 4), and run `uv lock`.
  Measured: removed after the week, the package stays; removed sooner, `uv lock` moves it back.

**Letting a security fix through, JS.** Add `min-release-age-exclude[]=<name>` lines to `app/.npmrc`
(npm: "Packages whose names match `min-release-age-exclude` are exempt from this filter"; a name or
a glob), with a comment saying which fix and when the lines can go:

```
min-release-age-exclude[]=vite                 # in app/.npmrc, then:
npm update vite
```

- **Exempt what the fix requires as well.** A fix can require releases as young as itself, and npm
  then stops: exempting `vite` alone gave "No matching version found for postcss@^8.5.35 with a
  date before …". The message names the next package to exempt.
- **The lines stay until the release is a week old** (measurement 4: without them the next
  `npm update` moves the fix back), then come out in the monthly session's step 4.

### 6. JavaScript / Node dependencies

Everything above §5 was written for the Python surface. `app/package.json`, `app/package-lock.json`
and the Node toolchain are governed by the same **latest-stable-by-default** principle, with the
rules below. Added 2026-08-03 (PR #929 exposed the omission).

**6a. Triage order for a transitive JS advisory** (reported by the audit script). Most of the time
you stop at step 2.

1. `npm ls <pkg>` — find the parent. A transitive dep is a symptom; the parent is what you control.
2. **Check for a patched release inside the range already declared.** Compare the parent's declared
   range (`npm view <parent>@<ver> dependencies.<pkg>`) against what the registry has
   (`npm view <pkg> versions --json`, `npm view <pkg> dist-tags`). A major line upstream has moved
   off is often still receiving backports — the fix may already be inside the range you accept.
3. Read npm's own hint (run `npm audit` by hand — it remains useful interactively even though no
   gate invokes it): *"fix available via `npm audit fix`"* means a semver-compatible fix exists.
   *"requires --force"* or *breaking change* means the in-range option is gone.
4. Only then consider a parent major bump or an `overrides` entry — and check § 6c first.

**6b. `overrides` is a pin, and carries a pin's obligations.** An `overrides` entry in
`package.json` forces a transitive version for every consumer and **silently outlives the advisory
that motivated it** — nothing revisits it. Same rule as § 3: it must say *why* and reference this
ADR. Prefer an in-range fix (§ 6a step 2) or a parent bump; reach for `overrides` only when neither
exists.

**6c. Check the runtime ceiling before any parent major bump.** The Node version caps the
dependency tree, and the cap is invisible until an advisory lands:

```
Node 20  →  jsdom ^29  →  undici 7.x   (EOL 2026-04-30 — migrated away 2026-08-05)
Node 24  →  jsdom 30   →  undici 8.x   (jsdom 30 engines: ^22.22.2 || ^24.15.0 || >=26.0.0)
Node 24  →  jsdom 31   →  undici 8.x   (jsdom 31.2.0 engines: the same; taken 2026-12-19, #1785)
```

**The repo runs Node 24 (LTS Krypton) as of 2026-08-05**, having migrated off end-of-life Node 20.
The version is pinned in **four places that must move together**: the two `setup-node` steps in
`../.github/workflows/ci.yml` (`js_tests` and `css_freshness`, both `node-version: '^24.15.0'`), plus
`app/package.json` `engines.node` (the same `^24.15.0` — the Node 24 LTS line at jsdom's floor, the
same for jsdom 30 and 31; the caret excludes non-LTS 25.x, which neither supports) and `app/.nvmrc`
(`24`) for local dev. (Another pin, `dependency-audit.yml`'s `js_audit` setup-node step, left with
the osv-scanner consolidation — the scheduled audit no longer runs Node at all.) The `setup-node`
steps use the range rather than a bare `'24'` on purpose: with the default `check-latest: false`,
`'24'` can select an older cached `24.0–24.14` below jsdom's floor, so the CI pins mirror
`engines.node` exactly.

`.nvmrc` names the line, not a floor — nvm has no caret syntax, and `nvm use` can resolve a bare `24`
to an already-installed `24.0–24.14`. So `app/.npmrc` sets **`engine-strict=true`**, which hard-fails
`npm ci` / `npm install` on any Node below `engines.node` instead of silently installing and testing
under an engine-mismatched runtime. That makes the `^24.15.0` floor authoritative for **every** local
path, not just nvm, and is the real backstop behind the pins above. Bumping the workflows without the
local-dev pins (or vice versa) leaves contributors on a different toolchain than CI. The Node 24 floor is what unlocked jsdom 30 and moved undici onto the
8.x line. Before any future parent major bump, re-check this ceiling — a dependency that needs a
newer Node forces a runtime migration, so plan it before the gate is red, not during.

**6d. Verification for any JS dependency change.** `npm ci` first — **without it this recipe can
pass vacuously.** `npm audit` reads the lockfile, but `npm run test:js` executes whatever is in
`node_modules`, and `./dev quality` never installs. In a checkout whose `node_modules` predates the
change (a colleague's branch, a lockfile-only diff, a revert), the tests would green-light a
resolution they never loaded. `npm ci` deletes and reinstalls exactly the lockfile — the same step
the `js_tests` CI job runs.

```
npm ci                             # install the REVIEWED resolution — never skip on a lockfile diff
./dev audit-deps                   # osv-scanner over both lockfiles (same script as CI + check 8)
npm run test:js                    # vitest's jsdom environment now exercises the installed tree
./dev quality                      # full gate
```

**The routine pass by hand** (when Renovate's lock PR did not carry the JS half, § 4) is `npm update`
before that recipe, inside the waiting period `app/.npmrc` sets (§ 5b). Three files follow the lock
and no local check rebuilds them:

```
npm update                         # the newest each range allows, at least a week old
npm ci
npm run vendor:copy                # static/vendor/chart.js follows the lock (tests/js/vendored-chartjs.test.js);
                                   # it also writes static/vendor/frappe-gantt/, which is not tracked: delete it
npm run css:prod                   # static/css/output.css follows tailwindcss; CI's CSS Freshness job
                                   # compares it, ./dev quality does not
                                   # then bump CACHE_VERSION in static/service-worker.js if either file changed
```

**6e. The accept mechanism, and the all-severities policy (closed 2026-08-07).** Historically this
section recorded a gap: `npm audit` had no per-advisory accept mechanism, so an advisory with no
upstream fix would have hard-blocked `./dev quality` with no documented way to proceed — the reason
the scheduled audit stayed advisory and no dependency audit could be a required check.

The osv-scanner consolidation closed it. **`app/osv-scanner.toml` is the ONE dispositions file for
both ecosystems**: each accepted advisory carries an `id`, a `reason` naming why it is unfixable
today and what unblocks it, and an **`ignoreUntil` expiry** — the scanner re-raises the finding the
day it lapses, so acceptance is a dated decision the tooling re-examines, not a permanent exemption.
Delete the entry the moment an upgrade path exists (One Path Forward). With the escape hatch in
place, the PR-side audit (`dep_audit`) is a **required** check.

**Severity policy — ruled 2026-08-07: ALL severities, both ecosystems, everything dispositioned.**
The former JS `--audit-level=moderate` floor was a *workaround* for the missing accept mechanism —
the only available valve against unfixable low-severity noise — and was deleted together with that
gap. A severity floor is a structured silent drop: nobody ever sees what falls below it, and a
finding with no severity metadata has no honest place under one. Now every advisory in either
lockfile is reported and either fixed or accepted with a reason. If low-severity churn ever becomes
a real cost, the JSON output carries per-finding severity + CVSS, so a post-filter is a small,
*informed* change — the reverse order (filter first, learn never) was rejected deliberately.
Measured at the ruling: the JS surface had zero findings at any severity, so the unification cost
nothing on day one.

**6f. `allow-remote=all` in `app/.npmrc`: npm 12 cannot otherwise rebuild this lock (2026-12-18).**
From 2026-09-15 every Renovate attempt to rebuild `package-lock.json` ended in
`EALLOWREMOTE … Refusing to fetch "https://registry.npmjs.org/@tailwindcss/oxide-wasm32-wasi/-/…tgz"`.
Read from npm's source and reproduced on the laptop with npm 12.2.3:

- **npm 12 changed a default.** Its documentation for `allow-remote`: "Limits the ability for npm
  to fetch dependencies from urls", and "As of npm 12 the default is `none`". In npm 11, which
  Node 24 ships and CI and the laptop run, it is `all`. The same documentation says tarballs on the
  configured registry's host "are still installed normally".
- **npm's lock builder does not keep that promise for a package that bundles its dependencies.**
  To read what such a package bundles it extracts the tarball by its URL, and the check counts
  that as a URL dependency. The installer exempts a registry tarball at the same step; the lock
  builder does not (npm/cli issue #9800, open, reproduced there on 12.2.3 with this same Tailwind
  package). `@tailwindcss/oxide-wasm32-wasi` bundles six.
- **So it fails only when npm 12 has to resolve that package afresh:** a rebuild from no lock
  (Renovate's lock maintenance) and any update that moves Tailwind. `npm ci` passes, and so did
  Renovate's `vitest` and `jsdom` PRs, which resolve nothing that bundles.
- **The line cures it, measured:** with `allow-remote=all` in the project's `.npmrc`, npm 12.2.3
  rebuilt the lock from nothing. `root` does not (the fetch is not the root's). Under npm 11 the
  line states the default, so nothing changes where SKUEL installs.
- **What it gives up:** under npm 12 a dependency anywhere in the tree may again name a tarball
  URL, as it may under npm 11 today. One would show in a lock diff as a `resolved` outside
  `registry.npmjs.org`. npm's documentation names this file as the place: "Opt in explicitly per
  project (in `.npmrc`)".
- **Not stated by Renovate's documentation:** which npm it runs, and that it reads a committed
  `.npmrc` when its own `npmrc` option is unset (it says only that setting that option overrides
  the repository's file). Whether Mend's run takes the line is read from the `renovate/artifacts`
  check of the next lock PR ([the ledger](../roadmap/dependency-catch-up.md)).
- **Remove the line** when npm's lock builder exempts registry tarballs (#9800 closed in the npm
  Renovate runs).

---

## Consequences

**Positive**

- What runs is one exact, reviewed set of versions, and `./dev deps` shows how far it is behind.
- A major version can arrive only as its own PR: the range stops uv, and the approval rule stops
  Renovate. The monthly lock PR can be merged as it is opened.
- Every line that departs from the rule says why, in `pyproject.toml` and here.
- uv, like every package, moves by a PR.

**Negative / trade-offs**

- `pyproject.toml` no longer names the tested version. `uv.lock` and `./dev deps` do.
- A ceiling can hold a package back without saying so: if a later release of one package needs a
  capped package's next major, uv keeps the older release of the first. `./dev deps` shows the gap;
  nothing explains it.
- The packages with no ceiling (§ 1) and every indirect package still cross majors in the lock PR.
  CI is their test.
- A Renovate PR that has fallen behind `main` needs its rebase box ticked before it can merge
  (§ 5a). That is the price of not rebuilding every open PR on every push.
- A security fix younger than a week needs the exemption line and its later removal (§ 5b).
- The scheduled audit files an issue rather than blocking a merge. That is deliberate (§ 6e), and
  the cost is real: a red scheduled run is easy to ignore in a way a red PR check is not.

### Deferred: TC/UP037 annotation-modernization sweep — ruled 2026-08-28, two dispositions

Ruff `target-version` was bumped to `py314` in PR #340 (June 2026) with three rules suppressed in
`pyproject.toml`. **These counts live here and nowhere else** — `CLAUDE.md` and `pyproject.toml`
name the command instead of a number, because a copied count decays in both directions: the UP037
figure below was stale within a day, and TC003 was written as `161` into two files on a tree that
measured `162`. Baseline at `fd08f3bd7`
(`uv run ruff check --select TC002,TC003,UP037 --statistics .`): UP037 **1222** (all marked
safe-fixable), TC003 **162**, TC002 **91**. They were two kinds of work, and only one of them is
still work:

- **`TC002` / `TC003` — permanent ignore, never a sweep.** Moving an import under `TYPE_CHECKING` is
  only safe where nothing evaluates the annotation at runtime. `[tool.ruff.lint.flake8-type-checking]
  runtime-evaluated-base-classes` already exempts `pydantic.BaseModel` and `fasthtml.common.ft`
  subclasses, so what the counts contain is exactly the residue ruff cannot see: FastHTML route
  handlers, whose signatures the *local* `@rt` decorator introspects at registration (not expressible
  as a `runtime-evaluated-decorators` entry — those take dotted paths), plus every
  `get_type_hints`-style consumer. A bulk move turns a lint pass into a bootstrap-time `NameError`.
  Enable either rule only per file, after checking no annotation in it is evaluated; the pyproject
  comment now says *permanent*, not *deferred*.
- **`UP037` — swept 2026-09-16 (PR #1347), the rule is live.** Under 3.14's deferred evaluation
  the quotes are redundant and ruff marks every fix safe, so the sweep was one mechanical
  `uv run ruff check --select UP037 --fix .` in a merge lull (1244 sites, 315 files at `78cef10f7`)
  and the `"UP037"` ignore came out of `pyproject.toml` with it. The one hazard is the mirror image
  of the TC one, and it is what the live rule now guards against at lint time instead of at boot: a
  quoted name imported only under `TYPE_CHECKING` is inert as a string but, unquoted, becomes a
  deferred reference that raises `NameError` the moment something introspects that signature — the
  FastHTML bootstrap gotcha. The sweep was therefore verified by a check that actually COMPOSES the
  app: `./dev test-integration`, whose `tests/integration/conftest.py` app fixture (`skuel_app`)
  calls `bootstrap_skuel()` — the function `main()` runs, which builds the services and registers
  every `@rt` handler, the moment FastHTML evaluates the signatures. A bare `import main`
  registers nothing (`main()` is `__main__`-guarded) and `./dev smoke` renders static fixtures
  without a server, so neither can see that failure. It fired: FastHTML reads with `eval_str=True`,
  which evaluates a whole-string annotation — so a handler typed `-> "FT"` had failed at
  registration long before — but a quote NESTED in a subscript, `Result["FT"]` or
  `Result[list["TaskDTO"]]`, evaluates to a `ForwardRef` inside a real object and was inert.
  Unquoted, the inner name is evaluated at registration: eight handlers in two route files
  (`activity_reports_ui`, `orchestration_routes`) raised `NameError` at bootstrap and their
  types became runtime imports. The readers on 3.14's default `inspect.signature()` /
  `get_type_hints()` changed class the same way — three unit tests and one production site
  (`with_error_handling`'s uid extraction), which the unit tier caught and which now read in
  `Format.FORWARDREF`. That is the standing remedy: a `@rt()` handler uses a real import; a
  reader that needs only names never evaluates; a reader that needs types supplies its
  namespace. Never a `# noqa: UP037`, never re-ignoring the rule. `[tool.black]`'s
  `target-version` moved to `py314` in the same PR — its `py312` lag was pinned to this sweep and
  had no other reason. The record: `docs/roadmap/done/py314-annotation-sweeps.md`.

mypy/pyright type-check against the line in use either way — neither backlog was ever a correctness gap.

**The move to `py315` (2026-12-19) asked for no sweep.** Ruff 0.17.7 at `py315` reports nothing
that `py314` did not (`uv run ruff check --target-version py315 .`, and `ruff format --check` with
the same flag, both clean on the tree that moved), so no rule was turned on or off with it.
