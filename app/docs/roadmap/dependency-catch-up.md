---
title: "Dependency Catch-up — Ledger"
updated: 2027-01-01
status: "active — ruled 2026-12-18; rows 1 (the policy, #1854), 2 (the routine pass, #1141 and #1859), 3 (the Neo4j server image, #1858), 4 (FastHTML 0.15, #1862), 5 (the Anthropic SDK 2, #1866), 7 (the staged packages, #1860), 8 (the JS development majors, #1236 and #1785) and 9 (Python 3.15, #1867) done; row 6 (Hugging Face 2) held until the BGE embeddings work, by Mike's ruling of 2026-12-19; rows 10 and 11 open; one fresh context per PR"
registered: 2026-12-18
ruled: 2026-12-18
---

# Dependency Catch-up — Ledger

**Status:** ACTIVE. Mike ruled on 2026-12-18. One pull request per row, each in a fresh context.
The **Status** column of [§ The rows](#the-rows) is the progress ledger.
**Policy:** [ADR-067](../decisions/ADR-067-dependency-upgrade-policy.md), amended by row 1.
**Measured on:** `main` at `17a02dc2e`, 2026-12-18. Re-measure before relying on a figure:
`./dev deps` for the Python packages, `npm outdated` for the JS ones.

## Why this arc exists

The pinning worked and the moving did not. Every Python package SKUEL runs is held at one exact
version in `uv.lock` (159 of them), and nothing was known vulnerable. But Renovate's last merged PR
was #1076 on 2026-08-21, and its weekly lock PR could not be merged as opened: it carried every
major at once and did not raise the floors the policy then required. So packages fell behind until
the CVE audit went red or someone ran a pass by hand (#1598, 2026-10-22). On 2026-12-18, 36 of the
53 direct Python packages and all six JS ones were behind their newest release.

Row 1 changes how packages are pinned and proposed. The rows after it move them.
[Updating Software](../guides/UPDATING_SOFTWARE.md) sets a plain update command beside what these
rows did, and says what the difference is for.

## The rulings (Mike, 2026-12-18)

1. A major version arrives only as its own PR (ceilings in `pyproject.toml`).
2. "Each floor names the locked version" is let go. The lock says what runs.
3. Cadence: once a month, when the Neo4j pin check turns `./dev quality` red. In that session: the
   Neo4j server bump, Renovate's lock PR if green, at most one waiting major.
4. A release younger than a week stays out of the lock.
5. The Neo4j driver may move inside its 5 line. The 6.x driver stays a separate decision.
6. `stripe`, `python-slugify`, `rdflib`, `psutil` and `python-frontmatter` are staged work and stay.
   Amended the same day, once each was traced: `psutil` and `python-slugify` are removed, and
   `rdflib` is kept for future RDF/OWL tooling (row 7). Amended 2026-12-19: `python-frontmatter`
   is removed (ADR-067 § 3b: it re-serializes the frontmatter it was kept to preserve).
7. Python 3.15: after the backlog. Until then ADR-067 records 3.14 as the line in use.
8. #1599 (Renovate's Python 3.15 PR) is closed.

## The rows

| # | PR | What it does | Status |
|---|---|---|---|
| 1 | The policy (#1854) | Ceilings on the runtime packages, the waiting period, uv named in fourteen places, the Renovate settings, ADR-067 amended. Moves no package: all 159 (name, version) pairs in `uv.lock` are `main`'s. | merged 2026-12-18 (#1854, `f955f61e8`) |
| 2 | The routine pass | Everything inside its range, Python and JS. The Python half is Renovate's lock PR (#1141), merged as opened. The JS half by hand, with `setup-uv`, osv-scanner, the vendored Chart.js copy and npm's own waiting period (#1859). | done 2026-12-18: #1141 and #1859. See [§ Row 2](#row-2-what-was-done-and-measured-2026-12-18). |
| 3 | Neo4j server `2026.11.0` | The monthly image bump, as its own PR. | done 2026-12-18 in #1858, in place of Renovate's #1855. The new image stores a new database in another format, so unordered rows come back in another order; two tests had relied on the old one (ADR-067 § 3a). |
| 4 | FastHTML 0.15 | Alone: it is the framework, `typings/` is held to the installed version, and the last two patch releases needed a fix here. Lifts `<0.15`. | done 2026-12-19 in #1862: 0.14.31 to 0.15.3, with `htmx4=False` so that no SKUEL document loads HTMX 4. See [§ Row 4](#row-4-what-was-done-and-measured-2026-12-19). |
| 5 | Anthropic SDK 2 | Alone. 2.0.0 moves every request to a new API version and a new auth header, and the tests mock the client: one real call in FULL tier before merge. `scripts/docs_update.py` uses the SDK too. Lifts `<2`. | done 2026-12-19 in #1866: 1.17.0 to 2.20.0, with no call changed. The one real call passed (Mike's, through the adapter). See [§ Row 5](#row-5-what-was-done-and-measured-2026-12-19). |
| 6 | Hugging Face 2 | Alone. 2.0.0 replaces its HTTP library: one real embedding call before merge. Lifts `<2`. | held, by Mike's ruling of 2026-12-19: the package is not needed now, and the BGE embeddings are wanted. `HuggingFaceEmbeddingAdapter` is staged code (ADR-068): `create_embedding_client()` returns the OpenAI adapter, and only tests build the Hugging Face one. The major is taken as the first PR of ADR-083's Arc 3, with its one real embedding call (ADR-067 § 3). |
| 7 | The staged packages | Remove the two with no purpose left; record what the others wait for (ADR-067 § 3b). | done 2026-12-18 (#1860). Mike, the same day: `resend` stays (his "except Resend" was a mistake); once each staged package was traced, `psutil` goes ("its purpose was deleted": the service that would have used it left in #1572), `python-slugify` goes (no purpose recorded), and `rdflib` stays for future RDF/OWL tooling. `stripe` and `python-frontmatter` stay. The lock lost three packages (those two and `text-unidecode`) and nothing else moved. `python-frontmatter` followed on 2026-12-19, once it was measured: ADR-067 § 3b. |
| 8 | JS development majors | `vitest` 5 (#1236) and `jsdom` 31 (#1785), each by a tick on the dashboard. Both accept the Node SKUEL runs. | done 2026-12-19: Renovate's #1236 (`1dd2287d8`) and #1785 (`f7fd71d2f`), each merged as opened, with no change to SKUEL's own files. `vitest` 4.1.12 to 5.1.2, `jsdom` 30.1.3 to 31.2.0. See [§ Row 8](#row-8-what-was-done-and-measured-2026-12-19). |
| 9 | Python 3.15 | One hand-written PR over every place ADR-067 § 2 lists. The lock installed on 3.15.3 and the unit tier passed there on 2026-12-18; the integration tier was not run on it. | done 2026-12-19 in #1867: 3.14 to 3.15 (3.15.3), `requires-python = ">=3.15,<4.0"`, no package moved. 3.15 lets a dict comprehension unpack, and two AST readers had to read one. See [§ Row 9](#row-9-what-was-done-and-measured-2026-12-19). |
| 10 | Later, each a decision of its own | Deepgram's current major (the cap's planned end, ADR-067 § 3); HTMX 2 and a watcher for the other vendored browser files; the Neo4j 6.x driver (before Python 3.16); Node 26; the dev-only Prometheus and Grafana images; the two floating image tags (`caddy:2-alpine`, `fireflyiii/data-importer:latest`). | open |
| 11 | Renovate proposes the osv-scanner bump | Ruled by Mike on 2026-12-18: yes, built in the next monthly session. A regex rule in `renovate.json` over `.github/actions/install-osv-scanner/action.yml` opens a PR with the new version; the person merging it pastes the new checksum from the release's `osv-scanner_SHA256SUMS` (Renovate's documentation does not state that it can). The pin sat at 2.5.0 from August to December because nothing watched it. | open: the next monthly session |

## Row 2: what was done and measured (2026-12-18)

**The Python half was Renovate's lock PR, merged as opened** (#1141, head `aff868dba`): the first
time the policy could do that. Its lock moved 66 of the 159 packages, added `opentelemetry-api`
(`anthropic` 1.17.0 brings it) and dropped `six`. No capped package left its range, and its
youngest file was a week and a day old. Its CI ran the unit and integration tiers; the
integration tier was run on the laptop on the same lock as well.

| Looked at | Found |
|---|---|
| The driver, 5.26.0 to 5.28.8 | The integration tier passed. With the live graph it now negotiates **Bolt 5.8**, where 5.26.0 negotiated 5.7 (`./dev neo4j-identity`, read-only); the same with a container of the pinned image. ADR-067 § 3 and § 3a say so. |
| `python-fasthtml`, 0.14.14 to 0.14.31 | No work needed: `tests/unit/test_fasthtml_stubs.py` and the rest of the unit tier passed as they were. |
| `python-dateutil` 3 to 4 (`python-fasthtml` brings it) | FastHTML calls `dateutil.parser.parse` only, to cast a `date` parameter, and SKUEL declares none outside the path. Its changelog for 4.0.0: Python 3.11 at least, `six` gone, a stricter `isoparse`, and nothing about `parse`. |
| `isort` 9 | Nothing runs `isort`: Ruff sorts imports. It is declared in the development group and configured in `pyproject.toml`, and that is all. |
| `openai`, 3.37.0 to 3.66.0 | The tests mock the client, and no suite makes a real call. No real call was made here either: one in FULL tier is Mike's to ask for. |
| The seven first-number changes | As recorded below: all without a ceiling by design. `stripe` is 17.1.0, not that day's 17.2.0 (the waiting period). |
| The boot smoke test (ADR-067 § 4) | Passed, with `TZ=UTC` written before the command: the driver then refused a process whose clock was not pinned to UTC, and a bare `python -c` pinned nothing. |

**The JS half was done by hand** (#1859), because #1141 could not carry it.

- **Why Renovate could not rebuild `package-lock.json`, found.** Renovate runs npm 12, where
  `allow-remote` defaults to `none`, and npm's lock builder counts the tarball of a registry
  package that bundles its dependencies as a URL dependency (npm/cli issue #9800, open).
  `@tailwindcss/oxide-wasm32-wasi` is such a package. Reproduced on the laptop with npm 12.2.3,
  with Mend's exact message. `allow-remote=all` in `app/.npmrc` cures it there; under npm 11,
  which CI and the laptop run, the line states the default. ADR-067 § 6f has the whole account.
  **Not yet seen: Mend's run taking the line.** Read the `renovate/artifacts` check of the next
  lock PR (Monday's rebuild, or the first run after this merge).
- **npm's waiting period is set**: `min-release-age=7` in `app/.npmrc`, measured first (ADR-067
  § 5b). Being set, it moved nothing, and `npm ci` is not affected. One difference from uv:
  `npm update` moves a young release that is already locked back, so the three-day-old vite fix
  (#1844) needed five `min-release-age-exclude[]` lines, for vite and the releases it requires.
  **They come out once rolldown 1.5.1 is a week old (2026-12-23)**: the next monthly session's
  step 4.
- **What moved**: `tailwindcss` and `@tailwindcss/cli` 4.3.3 to 4.3.5, `chart.js` 4.6.1 to 4.6.3
  (and the vendored copy with it), and 76 indirect packages. Nothing moved down, and the youngest
  release brought in was eight days old. `frappe-gantt` stayed at 1.2.2: 1.3.0 and 1.4.1 were six
  days and one day old. npm 12.2.3 writes the same lock from the same files.
- **`static/css/output.css` was rebuilt** on Tailwind 4.3.5 and read rule by rule: the same rules,
  written differently (`var(--x, )` for `var(--x,)`, the `group-hover` and `peer-disabled`
  selectors regrouped at the same specificity, `rounded-full` as 2147483647px). No page was
  opened to look. `CACHE_VERSION` went to `skuel-v46` for it and for the Chart.js copy.

**The tools.**

- **`astral-sh/setup-uv`** v10.0.1 to v10.4.2 in all twelve steps, in place of #1309 (closed with
  its branch). Its release notes between the two change no input SKUEL sets.
- **osv-scanner** 2.5.0 to **2.7.1**, not 2.8.0: 2.8.0 was one day old, and the waiting period's
  reason holds for a binary CI runs. The checksum is the one its release publishes
  (`osv-scanner_SHA256SUMS`), and the audit passed with it over both new lockfiles.
- **uv**: 0.14.0 is still the newest, so the one-PR-over-fourteen-places behaviour is still unread.

**Carried forward:**

- **Nothing proposes an osv-scanner bump, still.** Renovate's regex manager can propose the
  version line (documented). Its documentation does not state that any datasource updates the
  SHA256 of a release file, so such a PR would arrive with the old checksum and a red install
  step, to be finished by hand. Not added in row 2; Mike ruled the same day that it is built in
  the next monthly session (row 11).
- **The open Renovate PRs**: #1236 and #1785 (row 8). #1141 opens again at its next rebuild, as
  every week.

## Row 4: what was done and measured (2026-12-19)

**`python-fasthtml` 0.14.31 to 0.15.3** (#1862), written by hand. The Dependency Dashboard line
(#947, "update dependency python-fasthtml to >=0.15.3,<0.16") was left unticked. The ceiling is
now `<0.16`. The floor stays at 0.14.14, which already accepts the one argument this row adds.
0.15.4 and 0.15.5 (2026-12-15, a Unix-socket proxy) were under a week old. Nothing else in the
lock moved: 156 packages before and after, with fastcore 2.3.19 and Starlette 1.10.0 unchanged.

**The one answer 0.15 would have changed, and the opt-out.** 0.15.0 ("Default to HTMX 4 with
configurable `htmx_cfg`") makes `htmx4=True` the default of `fast_app`. FastHTML wraps a fragment
answered to a request without `HX-Request` in a document, built from its own default headers and
then the app's. With SKUEL's call unchanged on 0.15.3, that document carried
`<meta name="htmx-config" …>` and `htmx.org@4.0.2` from a CDN where it had carried
`htmx.org@2.0.7`. Measured with a route dump of the real app against a container of the pinned
image, seeded through the vault sync: of 30 doors, only `GET /tasks/content` without `HX-Request`
differed. The `fast_app(...)` call that builds the app SKUEL serves (`_create_web_app` in
`scripts/dev/bootstrap.py`) now sets `htmx4=False`.
This is the orchestrator's ruling, made on Mike's behalf and his to reverse: which HTMX major a
SKUEL document loads is row 10's decision, not a default's. With the argument, all 30 doors answer
byte for byte as on `main`. `tests/unit/test_web_app_page_shell.py` builds the app through that
call and holds the result; without the argument it fails. FastHTML's documentation calls
`htmx4=False` "legacy HTMX 2": its `fast_app` signature comment, its `skill.py`, its concise guide
and its `htmxv4_migration` guide. None of them, and not the changelog, names a release in which it
goes.

| Looked at | Found |
|---|---|
| 0.15.0: HTMX 4 by default, `htmx_cfg` | As above. `upload_pb_attrs` now defaults to `htmx4=True`; SKUEL does not call it. |
| 0.15.1: the partial helpers (`Replace`, `Morph`, `Append`, `Prepend`, `Before`, `After`, `Clear`, `Delete`, `Partials`); `run_js`, `clear` and the toaster move off `hx_swap_oob` | SKUEL uses none of them. No first-party file imports `run_js`, `clear`, `setup_toasts`, `Partial` or the new helpers from FastHTML, and none star-imports it. |
| 0.15.2: `ws` paths optional; the `APIRouter.__getattr__` fix | SKUEL uses neither. Its one WebSocket is Starlette's `WebSocketRoute` (`adapters/inbound/device_routes.py`), and it has no `APIRouter`. |
| 0.15.3: parameter lookup refactored | Read in the installed source. The sources are read in the same order, a missing required field gets the same 400, and a failed cast of a path parameter the same 404. The same names count as special (`ws` and the prefixes of `request` and `session`). The untyped-parameter warning keeps the text that `pyproject.toml`'s `filterwarnings` turns into an error. `_find_ps` still merges the query string into the body data, so `read_json_body`'s reason holds. The route dump's malformed doors (a multipart body with a bad boundary and one with none, a JSON array, malformed JSON, `limit=abc`) answered as on `main`. |
| 0.15.3: `is_full_page` renamed `needs_page_shell`; `fill_form`, `html2ft`, SortableJS, OAuth `redir_url` | `needs_page_shell` is the exact negation of `is_full_page`. SKUEL names neither, and uses none of the others. |
| `typings/` | Nothing needed. `tests/unit/test_fasthtml_stubs.py` passed as it was. |
| The boot smoke test (ADR-067 § 4) | Passed on both locks against a container of the pinned image: 825 routes each, and the logs differ only in paths. |
| The unit tier | `main` (CI on `09108789e`): 18320 passed, 2 skipped, 2 xfailed. This row, on the laptop: 18324 passed, 2 xfailed. The four more passed are the two new tests and the two in `test_uid_grammar_vault_corpus.py`, which skip where there is no vault (CI). |
| The integration tier | `main` (the same CI run): 5684 passed, 11 skipped, 9 xfailed. This row, on the laptop: 5695 passed, 9 xfailed, nothing skipped, all 5704 collected. The run was stopped at 78% for low memory, with nothing failed, and the 91 files it had not reached were run on their own. The tier's skip sites ask for an embeddings service or vector-index support, so CI's eleven skips are read as those (inferred: its log does not name them). |
| `./dev smoke` | Passed: every page reached idle. |

**Carried forward:** what the document around a fragment opened as a document should load at
all. See [§ Open questions for Mike](#open-questions-for-mike).

## Row 5: what was done and measured (2026-12-19)

**`anthropic` 1.17.0 to 2.20.0** (#1866), written by hand. No suite reaches the provider, so the
one real call ADR-067 § 4 asks of a provider SDK major was made by Mike before the merge, and it
passed. The Dependency Dashboard line (#947, "update dependency anthropic to v2") was left
unticked. The ceiling is now `<3`. The floor stays at 1.0.0: SKUEL's calls are the same
methods with the same arguments on both lines, and use nothing a 2.x release added. 2.20.0
(2026-12-10) is the newest release a week old; 2.21.0, 2.22.0 and 2.23.0 were four, two and zero
days old. Nothing else in the lock moved: 156 packages before and after, with `httpx2` 2.18.1 (the
SDK's HTTP library on both lines) and `httpx` 0.28.1 unchanged.

| Looked at | Found |
|---|---|
| The sentence in the row | Confirmed in the SDK's source: `anthropic-version` goes from `2023-06-01` to `2026-10-21`, and the key from `X-Api-Key` to `Authorization: Bearer`. The provider's migration guide says both, and that the API accepts a key in either header. |
| What the API version breaks (the guide's "Breaking changes") | `temperature`, `top_p` and `top_k`: a 400 on every model. SKUEL sends none, and sent none on 1.x, whose `messages.create()` already had no sampling parameter, so no Claude call samples differently. A `document` block in an assistant message, `citations` in a user message: SKUEL's messages are a role and a string. The Admin API's renamed fields: SKUEL calls no Admin API. |
| What the SDK changes (the guide's "SDK and CLI changes") | `MessageParam` becomes a union: SKUEL writes messages as dicts and never calls the name. `betas` leaves `models.retrieve()` and `models.list()`: SKUEL calls neither. The Bearer header: nothing in SKUEL reads or sets `X-Api-Key`. One credential per client: the adapter and the script each pass `api_key` alone. The license goes from MIT to Apache 2.0: SKUEL keeps no record of its dependencies' licenses. |
| The changelog, 2.0.0 to 2.20.0 | The one breaking entry is 2.0.0's, the API version. Of the rest, these reach SKUEL's calls: error classes for more statuses, all under `APIError` (2.5.0); the API's own message as an error's text (2.17.0); a connection dropped while a response is read raised as `APIConnectionError` (2.18.0); auth headers hidden in debug logs (2.18.0). |
| The defaults | SKUEL sets none of them and takes the SDK's: a 600 s timeout (5 s to connect), 2 retries, the same connection limits and the same headers. All are as on 1.17.0. The new 5-minute idle timeout (2.19.0) is for streams, and SKUEL does not stream. `max_tokens` is SKUEL's own on every call. |
| `core/utils/exception_types.py` | Unchanged. The four classes it imports keep their parents, and every status error is still under `APIError`, so `ANTHROPIC_EXCEPTIONS` catches what it caught. |
| `adapters/external/llm/anthropic_adapter.py` | No call changed. Two comments gave the 1.x SDK as the reason no `temperature` is sent; they now give the API version. |
| The tests | Each test of the adapter replaced the SDK client with a `MagicMock` and the block types with fakes, so none read what is sent, and all would have passed with a wrong version or header. `tests/unit/test_anthropic_chat_adapter.py` now sends through the real SDK to an `httpx2.MockTransport`. It pins `anthropic-version: 2026-10-21`, the Bearer header and a body with no sampling parameter, and reads the reply through the SDK's own types. With 1.17.0 put first on the path, the version and header tests fail and the other nine pass. No other test builds or patches the SDK client: the caller and service tests use fake ports, and the integration tests replace the caller. |
| `scripts/docs_update.py` | What it calls is on 2.20.0 unchanged (`Anthropic(api_key=…)`, `messages.create`, `BadRequestError`, `TextBlock`). It tests `str(e)` for "credit balance"; that text is now the API's message, which still holds the phrase (built offline with the SDK's own constructor, on both versions). The script does not start on either line, though: it imports `extract_code_refs` from `scripts/docs_freshness.py`, which has none, and fails before any SDK code runs. Its default model, `claude-sonnet-4-20250514`, is retired. Neither is this row's to fix. |
| The type check | `mypy .` is clean, but it reads nothing of the SDK (`follow_imports = "skip"` for `anthropic.*`), so it could not have caught a break here. |
| The unit tier | `main` (CI on `151766c2c`): 18327 passed, 2 skipped, 2 xfailed. This row (CI on `d375e3221`): 18330 passed, 2 skipped, 2 xfailed; the three more are the adapter's new tests (eight became eleven). On the laptop: 18332 passed, 2 xfailed, with the two in `test_uid_grammar_vault_corpus.py`, which skip where there is no vault, passing. |
| The integration tier | `main` (CI on `151766c2c`) and this row (CI on `d375e3221`): 5690 passed, 11 skipped, 9 xfailed, the same. |
| The real call (Mike's, 2026-12-19) | One `messages.create` through `AnthropicChatAdapter.complete()`, with the key read through `get_credential`, the adapter's default model, no system prompt and `max_tokens=16`. The SDK's retries were off, and a second request was refused. It printed `anthropic 2.20.0, anthropic-version 2026-10-21, credential header Authorization`, then `model claude-sonnet-4-6, stop_reason end_turn, input_tokens 14, output_tokens 4`, `reply 'ready'`, `PASS`. So the API version takes the key as a Bearer token, and takes the empty `system` the adapter sends when a caller gives none. Two attempts before it were refused with 401 `invalid x-api-key`, one on 2.20.0 and one with the 1.17.0 wheel first on the path. The old line, sending `X-Api-Key`, failed the same way, which showed the stored key was no longer valid, not the new header; a new key passed. |

**Carried forward:** nothing.

## Row 8: what was done and measured (2026-12-19)

**`vitest` 4.1.12 to 5.1.2 (#1236, `1dd2287d8`) and `jsdom` 30.1.3 to 31.2.0 (#1785, `f7fd71d2f`)**.
Each was Renovate's own PR and merged as opened. Nothing was pushed to either branch, and neither
needed a change to any of SKUEL's own files. The ledger PR afterwards updated the lines that still
named jsdom 30: ADR-067 § 2 and § 6c, `CLAUDE.md`, and comments in `ci.yml` and `app/.npmrc`.

| Looked at | Found |
|---|---|
| The rebuilds | `main`'s protection is strict, so each PR had to be rebuilt on `main` before it could merge. #1236's rebase box was ticked at 03:39:09Z, and Renovate rebuilt it on `bd4936a46` at 03:40:21Z. The new lock was byte for byte the old head's, because `main`'s `package-lock.json`, `package.json` and `app/.npmrc` had not changed since #1859. No box was ticked for #1785. Once #1236 merged (04:00:55Z), #1785's lock conflicted with `main`'s (`git merge-tree`), and Renovate rebuilt it on `1dd2287d8` at 04:02:18Z. Both rebuilds are what `rebaseWhen: conflicted` describes. |
| #1236's lock | 159 → 145 package entries. Up: `vitest` and `@vitest/mocker` 4.1.12 → 5.1.2, `obug` 2.2.1 → 3.0.0, `tinybench` 2.9.0 → 6.2.5, `why-is-node-running` 2.3.0 → 3.2.1. Added: `@vitest/spy` 5.1.2, nested under `@vitest/mocker`. Removed: 15 packages that vitest 5 inlines or no longer needs. `vite` stayed at 8.4.4, now as a peer of vitest. The youngest release moved or added was 5.1.2 of the three vitest packages (2026-11-25, 23.7 days old when read), and 5.1.2 is vitest's `latest`. |
| #1785's lock | 145 → 138. Up: `jsdom` 30.1.3 → 31.2.0, and nothing else. Added: `bcp-47` 3.0.1 and `bcp-47-match` 3.0.0 (2026-12-04), `parse5-parser-stream` 8.1.1 (2026-11-07), and `is-alphabetical`, `is-alphanumerical` and `is-decimal` 2.0.1 (2021). Removed: 13, the CSS and selector packages that jsdom 31 replaces with its own implementation (`css-tree`, the `@csstools` and `@asamuzakjp` packages, and what they need). The youngest was `jsdom` 31.2.0 (2026-12-11T01:28Z, 8.1 days old). |
| Both locks | Nothing moved down, and nothing was resolved outside the registry (a diff of the two locks' package entries, `main`'s against the head's). |
| Why `jsdom` 31.2.0 and not 31.3.0 | 31.3.0 was published 2026-12-13T09:27Z, so it was 5.8 days old when Renovate rebuilt the branch. Renovate's `minimumReleaseAge` and npm's `min-release-age=7` both held it back. The range `^31.0.0` admits it, and #947 now lists it as `lock file @ 31.3.0` in the `renovate/js-minorpatch` branch, waiting on its release age together with `frappe-gantt` 1.4.1. |
| Node | vitest 5.1.2's `engines.node` is `^22.12.0 \|\| ^24.0.0 \|\| >=26.0.0`. jsdom 31.2.0's is `^22.22.2 \|\| ^24.15.0 \|\| >=26.0.0`, the same as 30's. So the `^24.15.0` pins stand (ADR-067 § 6c). CI's JS Tests job and the laptop both ran Node 24.24.0 and npm 11.21.3. |
| What vitest 5 changed that reaches SKUEL (its migration guide and the 5.0.0 notes) | Mocks are cleared before each test by default. An assignment to a DOM global now reaches jsdom's window. An unawaited `resolves`/`rejects` fails the test. `toThrow("")` matches any message. `it.each` titles are formatted by `pretty-format`. No config file is looked up in a parent directory. Reports go under `.vitest/`. The suite passed unchanged: every `resolves`/`rejects` in `tests/js/` is awaited, nothing calls `toThrow("")` or `vi.mock`, `vitest.config.mjs` is in `app/`, and a run writes no `.vitest/`. |
| What jsdom 31 changed that reaches SKUEL (its 31.0.0 to 31.2.0 notes) | CSS parsing, selector matching and computed styles have a new implementation ("computed values can differ"); every `querySelector`, and Alpine's transition code, read it. Focus now moves to the viewport asynchronously when an element stops being focusable; `alpine-modal` and `graph-components` assert focus. Two ordering fixes: `MutationObserver` callbacks and reassigned event handlers. `window.matchMedia` exists from 31.1.0, and `chat-shell.test.js` assigns its own over it. New rules for `Secure` and `__Host-` cookies; the tests set only a plain `csrf_token`. Parsing pauses at blocking scripts; the tests build no `JSDOM` of their own. The suite passed unchanged. |
| The JS tests | Before the row (`main` at `bd4936a46`, vitest 4): 23 files, 177 tests, one `TimeoutNaNWarning`. After #1236 (`1dd2287d8`): 23 files and 177 tests with the same names (`--reporter=verbose`, sorted and compared), and the same warning. vitest 5 also prints a new advice line about jsdom being created once per file (`pool: 'vmThreads'`); `isolate: true` in `vitest.config.mjs` is deliberate. After #1785 (its head `a3b3f2417`): 23 files and 177 tests with the same names, and no warning, in three runs on the laptop and in CI. |
| The warning jsdom 31 ends | The warning came from Alpine 3.14.8's transition code, `setTimeout(e._x_transitioning.finish, s+a)`, at the column in the vendored file that `node --trace-warnings` names. When `getComputedStyle(el).transitionDuration` is `0s`, that code reads `animationDuration` instead. jsdom 30.1.3 reports `"auto"` there, so the timeout is `NaN` and Node warns. jsdom 31.2.0 reports `"0s"`, so the timeout is `0`. Both values were read on both installs, with a short probe over `new JSDOM(...)`. |
| `./dev audit-deps` | No findings on either head (145 and 138 JS packages). |
| `renovate/artifacts` | Absent on both heads. Renovate's documentation says that by default (`statusCheckWhen.artifactError: "failed"`) it sets this check only when an artifact update fails. Neither update resolves a package that bundles its dependencies, so **it is still not seen whether Mend's npm takes `allow-remote=all`** ([§ Row 2](#row-2-what-was-done-and-measured-2026-12-18)). A lock-file maintenance PR, which rebuilds the lock from nothing, is the one that can show it. Mend's log needs a sign-in and was not read. |
| The review | Codex read each rebuilt head and found nothing. CodeRabbit's check was `skipping` on both. |
| `main`'s CI | Green to the end after each merge: `bd4936a46` (its run ended at 03:59:25Z, before #1236 merged), then `1dd2287d8` and `f7fd71d2f`, with JS Tests run on both. |

**What Renovate did, as read from #947 and the PRs:**

- **After #1862** (01:53Z): by the dashboard's edit at 01:53:59Z, the `python-fasthtml` line had left "Pending Approval". It had been there when read at 00:08Z, before the merge. Its "Detected" line reads `python-fasthtml >=0.14.14,<0.16`, with no update. By the same edit, the `renovate/js-minorpatch` line that [§ Row 2](#row-2-what-was-done-and-measured-2026-12-18) carried forward ("Branch not created because artifact update failed") read "Pending Status Checks: update dependency frappe-gantt to v1.4.1". That update is held back by its release age and has no branch yet, so the line shows nothing about the artifact failure.
- **After the tick on #1236** (03:39Z): Renovate rebuilt #1236 alone, within about a minute. #1785 and #947 were left as they were.
- **After #1236 merged** (04:00:55Z): Renovate rebuilt #1785, which now conflicted, at 04:02:18Z, and edited #947 at 04:02:24Z. vitest left "Open". In the same edit the `huggingface-hub` 2 line left "Pending Approval", and its "Detected" line lost the update it offered (`>=2.7,<3`).
- **After #1785 merged** (about 04:11Z): in the edit at 04:11:21Z, #947 has no "Open" section, so no Renovate PR is open. The `huggingface-hub` 2 line is back under "Pending Approval", offering `>=2.7,<3` again. `renovate/js-minorpatch` now reads "update js minor/patch (`frappe-gantt`, `jsdom`)", under "Pending Status Checks". **Why the `huggingface-hub` line left and came back is not explained**; that is for row 6 to read.

**A lesson for later rows.** `ci.yml` cancels a run in progress on the same ref
(`concurrency: … cancel-in-progress: true`). On `main`, a merge made while the previous merge's run
is still going leaves that run cancelled, not finished. This row waited: #1236 merged after
`bd4936a46`'s run had ended, and each run after it ended before the next merge.

## Row 9: what was done and measured (2026-12-19)

**Python 3.14 to 3.15** (#1867), written by hand over every place ADR-067 § 2 lists:
`.python-version`, `requires-python` and the lock's copy of it, mypy's and Pyright's target, Ruff's
and Black's `py315`, the eleven `setup-python` steps, the mypy job's cache key (named in no list
before; § 2 lists it now) and both images' `python:3.15-slim`. 3.15.3 (2026-12-08) is the newest
release on python.org, in `actions/python-versions` and as the image. No tool's version moved. The
Dependency Dashboard line (#947, "update dependency python") was left unticked. With this row the
arc's rows are done except row 6 (set aside), row 10 (each a decision of its own) and row 11 (the
next monthly session).

| Looked at | Found |
|---|---|
| `requires-python` | `>=3.15,<4.0`, the orchestrator's call to reverse. Nothing runs the code on 3.14 after this row, and Ruff's and Black's targets are floors by their own documentation; ADR-067 § 1 now says the floor moves with the line. |
| The lock | 156 packages before and after, no version, sdist or hash changed. It lost 738 `cp314` wheel entries, two of its four `resolution-markers` (the split on `python_full_version >= '3.15'`), and `anyio`'s `typing-extensions; python_full_version < '3.15'`. Every package installs on cp315 linux x86_64 from a wheel; `pywin32` is Windows-only on either line. |
| What 3.15 broke | PEP 798 lets a dict comprehension unpack (`{**m for m in ms}`), and the node then has no `value`. The form-field scanner in `tests/unit/ui/test_form_fields_use_components.py` raised `AttributeError` on such a file, and mypy at 3.15 reported its line. SKUEL034's reader in `scripts/lint_skuel.py` took the unpacked mapping for a key, so under `format_map` it missed a uid among the mapping's values, and under `join` it flagged one the join never renders (Codex's finding on this PR). The scanner now reads the key alone, and SKUEL034 reads the mapping as it reads a dict, with its caller's filters; each has a test that fails without the fix. |
| What 3.15 changed by default | UTF-8 mode (PEP 686): five text I/O calls in `core/` take the default; the laptop's locale was UTF-8 already, and both images report the mode on. `argparse`'s `suggest_on_error`: error text only. Nothing else in What's New reaches SKUEL's code (the PR's table). |
| The tools | uv 0.14.0, Ruff 0.17.7, Black 26.12.0, mypy 2.4.1 and Pyright 1.1.414 all take 3.15. Ruff at `py315` reported nothing it did not at `py314`, so no sweep. Pyright's 142 warnings are the same at both targets. |
| Warnings | None added. The unit tier has no warnings summary on either line. Importing all 1265 first-party modules raises the same 31 on both (`asyncio.iscoroutinefunction`, from `neo4j` and `fastcore`, filtered in `pyproject.toml`). |
| The unit tier | `main` (CI on `b5af3e41a`, CPython 3.14.11): 18330 passed, 2 skipped, 2 xfailed. This row (CI on `15cee917b`, CPython 3.15.3): 18332 passed, 2 skipped, 2 xfailed. The two more are this row's tests. The merged head (`04e62ea4a`) ran one more, from the review's fix: 18333 passed, with the integration tier unchanged. Neither run has a warnings summary. On the laptop on 3.15.3: 18334 passed, 2 xfailed. |
| The integration tier | `main` (CI on `b5af3e41a`, CPython 3.14.11): 5690 passed, 11 skipped, 9 xfailed. This row (CI on `15cee917b`, CPython 3.15.3): 5690 passed, 11 skipped, 9 xfailed, the same. Neither run has a warnings summary. |
| The other Python jobs | Lint, Type Check, Validate Documentation, Content Boundary and Render Smoke Test resolved 3.15.3 too. Every `.venv` cache key read `py3.15.3` and none was restored, so no job ran on a `.venv` built for 3.14. The mypy cache key reads `py3.15`. Dependency CVE Audit has no `setup-python`, and its `uv lock --check` is quiet, so its log names no interpreter. Generate Metrics runs on pushes to `main` only, and the three weekly workflows (`composed-test-run.yml`, `mypy-suppressions.yml`, `weekly-janitor.yml`) run on Mondays; none of them ran on the PR. |
| The images | Both built on `python:3.15-slim` from a `git archive` of the head, with no source build: `Dockerfile` (151 packages) and `Dockerfile.production` (`--frozen --no-dev`, 97). In each, with no network, every first-party module imports. `python main.py` in the production image stops at settings validation, as an unconfigured process does on any line. |

**For a developer:** `uv python install 3.15`, then `uv sync`: uv removes a `.venv` built on 3.14
and builds it again. On a branch still on 3.14, `uv sync` moves it back.

**Carried forward:** nothing.

## Open questions for Mike

- **What the document FastHTML wraps around a fragment should load.** It loads FastHTML's default
  headers: HTMX 2.0.7, `fasthtml.js`, Surreal and css-scope-inline, each from a CDN. Then it loads
  SKUEL's own (vendored HTMX 1.9.10, Alpine, the CSS), so that document loads two HTMX
  ([HTMX_VERSION_STANDARDIZATION.md](../guides/HTMX_VERSION_STANDARDIZATION.md) calls that the
  problem). Two requests reach it: a document load of a URL whose handler returns a fragment, and
  htmx's history restore of such a URL, which sends `HX-History-Restore-Request`. A page handler
  returns a whole `Html` and is never wrapped. On a history restore, htmx 1.9.10 keeps only the
  title and the body.
  `htmx=False` drops HTMX and `fasthtml.js` and keeps Surreal and css-scope-inline;
  `surreal=False` drops those two; `default_hdrs=False` drops every default header, the charset
  and viewport tags with them. Row 4 kept `main`'s answer (`htmx4=False`).

- **`python-frontmatter`: is ADR-070's line still what it waits for?** Answered 2026-12-19: no.
  Mike left it to a review, to be decided if the answer was clear. The package re-serializes the
  frontmatter it was kept to preserve, the vault writer never rewrites frontmatter, and the one
  later use ADR-070 names was ruled out by ADR-091. Removed: ADR-067 § 3b.

## What Renovate did after row 1 merged (read 2026-12-18)

Row 1 rests on behaviours Renovate's documentation does not state (ADR-067 § 5a). Its first two
runs under the new configuration were read the same day, from issue #947, the open PRs and the
rebuilt lock PR.

| Expected | Seen |
|---|---|
| The Python majors are lines waiting for approval on #947, not open PRs | Yes. `anthropic` 2, `huggingface-hub` 2, `neo4j` 6 and `deepgram-sdk` 7 are under "Pending Approval". No PR was opened for any. |
| `python-fasthtml` 0.15 and `httpx` 0.29 wait for approval the same way | Yes. The lines read "update dependency python-fasthtml to >=0.15.3,<0.16" and "httpx to >=0.29,<0.30": `replace` writes a new floor and a new ceiling of the same width. |
| The Python line (3.15) waits for approval, and its PR stays closed | Not on the first run: Renovate opened it again as #1856. The branch `renovate/python-3.x` was still there from #1853, and approval is asked only before a branch is created. Closed with its branch, it went to "Pending Approval" on the next run and no PR was opened. **A Renovate PR is closed with its branch** (`gh pr close <n> --delete-branch`), or it comes back. |
| The lock PR (#1141), rebuilt, crosses no first number on a capped package, and holds nothing younger than a week | Yes. Rebuilt by its rebase box (head `cd2c76114`): 66 packages moved, and no capped package left its range (`anthropic` 1.17.0, `huggingface-hub` 1.33.0, `neo4j` 5.28.8, `python-fasthtml` 0.14.31, `openai` 3.66.0 and not that day's 3.73.0, `httpx` and `deepgram-sdk` unmoved). Its youngest file is more than a week old. Renovate's uv accepted the duration and wrote the same `[options]` table. Seven packages changed their first number, all without a ceiling by design: `cryptography` 51, `isort` 9, the staged `stripe` 17 and `python-slugify` 9, and three indirect ones: `python-dateutil` 4, which `python-fasthtml` brings into the runtime, and `pymdown-extensions` 13 and `watchdog` 7, which only the docs tools use. Row 2 reads its CI and those seven before merging it. |
| No Renovate branch was rebuilt merely because `main` moved | **No: three were, on the run after #1858.** On the run after #1854, #1236 and #1141 were left behind `main` (the lock PR even though its lock was by then out of step with the new ranges). #1309 was rebuilt, and it conflicted with the workflow edits. #1785 was also rebuilt. After #1857 (documentation only, 08:41Z) nothing was rebuilt. After #1858 (10:11Z) #1141, #1236 and #1785 were all rebuilt within two minutes, with no box ticked (no edit of a PR body or of #947 by a person) and no conflict: #1858 changed `infrastructure/docker-compose.yml`, two documents and a test, and each of the three changes `package.json` or a lockfile. #1141's and #1785's changes were the same before and after; #1309, which changes workflow files only, was left. After #1141 (`uv.lock` only, 10:59Z) Renovate ran at 11:00Z and rebuilt nothing: #1236 and #1785 stayed behind `main`. So of four merges that day, the two that were followed by a rebuild nobody asked for (#1854, #1858) each changed a file Renovate reads for versions other than a lockfile (`pyproject.toml`, the workflows and Dockerfiles; the compose file), and the two that were not (#1857, #1141) changed none. That is a pattern over four merges, not a stated rule: `rebaseWhen: conflicted` does not hold as ADR-067 § 5a first recorded it, and each rebuilt branch ran CI again. The rebuilt branches all carry a `package-lock.json` change. Why is in Mend's log (developer.mend.io, Mike's login), which was not read. |
| uv is proposed as one PR over both Dockerfiles and all twelve workflow steps | Not testable yet: 0.14.0 is the newest uv. The dashboard lists `astral-sh/uv 0.14.0` under every workflow and `ghcr.io/astral-sh/uv 0.14.0` under both Dockerfiles, so all fourteen are seen. Read it at the next uv release. |

Also seen:

- **The Neo4j server PR (#1855) opened at once.** It had been "rate-limited" behind the five stale
  PRs. Its integration job failed, and row 3 was done in #1858 instead.
- **Node 26 is under "Pending Approval"**, held by the `npm` major rule (row 10).
- **"Branch not created because artifact update failed"** is still on the dashboard, for
  `renovate/js-minorpatch`: the JS lock problem carried forward above.
- **After #1859 merged (11:45Z)**, Renovate ran at 11:47Z. It rebuilt #1236 and #1785, which now
  conflicted with the new `package-lock.json` (what `rebaseWhen: conflicted` is for), and neither
  shows an artifact failure. #1309 was closed with its branch, and the dashboard reads
  `setup-uv v10.4.2` in all twelve workflow steps. "Branch not created because artifact update
  failed" is gone from the dashboard. `renovate/js-minorpatch` is now under "Pending Status
  Checks" with `frappe-gantt` 1.4.1, published 2026-12-17. That does not show that the
  `allow-remote=all` line works, because nothing else was left for that branch to propose. Read
  on 2026-12-18 at 13:50Z and again on 2026-12-19 at 00:00Z, unchanged.
- **New on the dashboard by 13:50Z: "Package lookup failures"**, reading `Failed to look up pypi
  package openai: no-result` for `app/pyproject.toml`. The cause is in Mend's log, which was not
  read.
