---
title: "UTC Instants Arc — Rulings & Contract"
updated: 2027-01-02
status: "done 2027-01-02 — every row merged (#1431–#1441, #1448–#1450, #1955–#1960) and the walk-through passed; the two changes ruled for after the arc are built (a file's completed_at, #1961, and a choice's and a habit's authored times)"
registered: 2026-09-27
ruled: 2026-09-27
---

# UTC Instants Arc — Rulings & Contract

**Status:** CLOSED 2027-01-02 — ruled 2026-09-27 (founder rulings R1–R8). Every row of the
[PR contract table](#pr-plan-contract) is merged, and the walk-through passed on the laptop on
2027-01-02 ([§ Verification](#verification-arc-close)). [§ What the arc leaves](#what-the-arc-leaves)
says what is true now, what was accepted and why, and what is open. Every PR ran in a **fresh
context**: PRs 1–2b from the cloud ([§ Running the arc in the cloud](#running-the-arc-in-the-cloud)),
PRs 3a–6b in one local session per row, and rows D, 7, 8a, 8b, 9 and the close under one orchestrator
session, a fresh builder per row ([§ Running the arc locally](#running-the-arc-locally-from-pr-3)).
This document was the single source of truth for the arc, and the **Status** column of the table its
progress ledger.
**Decision record:** [ADR-089 — Instants Are UTC; Days Belong to a Zone](../../decisions/ADR-089-instants-utc-days-in-a-zone.md).
**Closes:** [Naive-Local Timestamps Read as UTC](naive-local-timestamps-read-as-utc.md) (the case
file that registered the defect).
**Related:** the neo4j-cypher-patterns skill's Pattern 10 and Key Rules #17/#18
(`.claude/skills/neo4j-cypher-patterns/PATTERNS.md`, brought to the code in PRs 8a and 9);
[ADR-087](../../decisions/ADR-087-status-guarded-conditional-writes.md) (completion stamps go through
its guard); [ADR-070](../../decisions/ADR-070-bidirectional-vault-bridge.md) (the vault's `✅ date`
is a calendar value); [ADR-080](../../decisions/ADR-080-auradb-three-horizon-strategy.md) (one AuraDB
graph, written by the laptop and — once unparked — a UTC droplet).

---

## Intent

SKUEL records two kinds of time, and treated them as one:

- **Instants** — when something happened: created, updated, shared, submitted, completed, joined,
  viewed. A moment is the same everywhere; it should be stored once, in UTC, and never change when
  a person moves.
- **Calendar values** — which day it is for a person (due today, overdue, a habit's day, a daily
  note's date, a report's week) and how a moment reads to them ("3:40 PM", "2h ago"). These depend
  on where the person is.

When the arc was ruled, most writers stamped instants with the host's naive wall clock. Neo4j reads
an offset-less stamp as UTC, so on the development laptop (America/Vancouver, UTC−7) every such stamp
read seven hours old: the activity-report cooldown never fired and a share made a minute ago read
"7h ago". Two other clocks wrote true UTC — some into the same columns — and the laptop was at UTC+7
before 2026-03-27, so the stored corpus held four cohorts. The arc made every instant UTC, migrated
the stored cohorts, and made every calendar concept ask one zone: the user's own, with an app default.

Mike was to move to Thailand (UTC+7) for about eight months from late November 2026. Since the arc,
switching zone in Settings changes what "today" is and how times read; nothing stored changes.

## Founder rulings (2026-09-27 — do not re-litigate)

| # | Ruling |
|---|---|
| R1 | **Route: aware-UTC Python is the destination, reached through a UTC process pin as a temporary bridge.** The pin makes every naive writer write UTC at once with no writer edits, so the cutover is small; the sweep to aware datetimes then runs behaviour-neutral under the pin. |
| R2 | **A per-user zone with an app default.** `SKUEL_TIMEZONE` (`.env`, an IANA name, default `America/Vancouver`, validated at boot) is the zone of anyone who has not chosen one and of system work acting for no user. Each user sets their own in Settings: a validated list plus **"Use this device's time zone"** (the browser's zone, one click). The six stored `"UTC"` values were never chosen (the field's old default) and are cleared to follow the default. **No mismatch banner** ("Your device is in Bangkok time — switch?"): left out. |
| R3 | **Provenance: the laptop was at UTC+7 until 2026-03-27 and America/Vancouver since, with nothing in between** (Mike). The migration classifies each row by writer, shape, sub-second precision and date; an unclassified row stops the run and is listed for Mike. **Accepted residual:** naive rows written by the Docker app (`./dev up`, a UTC process) in the sandbox era, where no server-clock stamp sits beside them to reveal it. |
| R4 | **Timing: the cutover (PR 4) lands before 2026-11-01 and before the laptop's zone changes for travel.** A stamp written at UTC+7 before the cutover would be a fifth cohort. No fall-back hour exists: tzdata 2026.3 (host, the venv's `tzdata`, AuraDB) puts America/Vancouver on permanent UTC−7 from 2026-11-01 02:00 — the script still reads any repeated hour as its first occurrence. |
| R5 | **Each writer keeps its storage shape.** The migration moves digits, never shapes: an offset-less string stays offset-less (its digits become UTC), a native stays native. A string gains an offset only when its writer turns aware in the sweep. Every comparison or ordering of a stamp coerces with `datetime()` (Pattern 10). One shape for instants is not this arc. |
| R6 | **Left alone:** authored days relabelled as UTC midnight (`…T00:00:00Z`); the authored `+07:00` edge stamp; stamps nested inside JSON properties that no code compares (diagnostic metadata). **Amended at PR 0 review, confirmed by Mike (2026-09-27):** the census had it that the two habit-completion midnights are calendar days. They are not: `HabitCompletion.completed_at` and `Habit.last_completed` are instants (most writers stamp `datetime.now()`, and the scheduling analysis reads the hour), and the midnights are local midnights from the date-only path — so they are shifted like every other laptop-clock stamp, which keeps their day (left alone, they would read as the previous day). And a JSON-nested stamp that code compares as an instant (`Goal.progress_history[].date`, tested against report windows; 0 entries today) is migrated like a top-level stamp. |
| R7 | **The stopped local Docker sandbox is disposable** — not migrated. |
| R8 | **The pin is removed at the end of the arc (PR 9)**, not kept as a boot assertion. Ruff `DTZ` and forced-zone tests are the standing guards. |

## Architecture (at the close)

1. **An instant in Python is an aware UTC `datetime`.** `now_utc()` in
   `core/utils/timestamp_helpers.py` is the one clock; default factories use it; a naive datetime
   from storage means UTC and is made aware at the parse boundary (`from_neo4j_node`,
   `convert_neo4j_datetime`).
2. **An instant in the graph is UTC**, in whichever shape its writer produces (R5); every Cypher
   comparison or ordering of a stamp coerces with `datetime()`.
3. **A calendar value is local to a zone and never converted**: due and event dates, LOCAL TIMEs,
   daily-note dates, report-period tokens. A stored field's type says which it is: a `datetime` is
   an instant; a calendar value is a `date` or a LOCAL TIME. "Today" is today in the current zone. A
   stored instant's day is its date in the current zone (Python `astimezone(zone).date()`; Cypher
   `date(datetime({datetime: datetime(x), timezone: $zone}))`). A local period over instants is
   queried by its UTC bounds. Cypher never computes "today" with `date()` — the day comes in as a
   parameter.
4. **The current zone** is the signed-in user's choice, else `SKUEL_TIMEZONE`, resolved once per
   request into a request-scoped context variable (the pattern of `auth_state_var` in
   `core/utils/auth_context.py`). Work done for a named user outside a request (a vault sync for
   the vault's owner, a report generated for a user) resolves that user's zone explicitly.
5. **Display** renders an instant in the current zone, absolute and relative.
6. **Guards:** ruff `DTZ` over every tree but `tests/` and `scripts/migrations/`, and SKUEL038 over the
   same trees for an uncalled reference to the process's clock (`default_factory=datetime.now`, which
   `DTZ` does not see); forced-zone tests under `America/Vancouver` and `Asia/Bangkok`.

## The bridge (from PR 4 to PR 9)

From PR 4 to PR 9 the process clock was pinned to UTC at every entry point (the app, scripts, tests)
and asserted by every graph driver factory, so a naive `datetime.now()` was the UTC wall clock and
every naive writer wrote UTC. The stored corpus was migrated to UTC in PR 4. One constant,
`STORED_INSTANT_CLOCK` (PR 3), told the edge helpers what a stored stamp's digits mean; from PR 4 it
said UTC. Every PR after the cutover was behaviour-neutral hygiene, so the arc could pause at the
bridge with no live defect (R1).

PR 9 took the bridge down: the pin, its assertion and the constant are gone. A process runs in its
host's zone, every writer stamps aware UTC, and a stored value without an offset reads as UTC
(`as_utc`). What stays is the data-version guard: `Neo4jConnection.connect` refuses a populated graph
whose migrations are not applied.

---

## Verified ground truth (2026-09-27 — main `628c9c526`, AuraDB read-only)

A census workflow — 18 file slices and 5 tree-wide lenses, each followed by an adversarial
verifier, then a synthesis against a live AuraDB shape census — plus direct probes. Line numbers
drift: re-verify by symbol.

### Stored instants

128 stored properties hold an instant — 6,684 values:

| Cohort | Values | What it is | Migration |
|---|---|---|---|
| `L-str` — offset-less string holding the laptop's PDT wall clock | 1,098 | The mapper's `isoformat()` of a naive `datetime.now()` or default factory, across 57 properties: `created_at`/`updated_at` on Task, UserEntry, Choice, Event, Goal, Habit, Principle, Ku, PathStep, Exercise, Resource, Interaction, User, FormSubmission, ActivityReport, HabitCompletion, the `*Template.updated_at`, OWNS and the lateral edges; `ActivityReport.period_*`/`data_cutoff`, `Choice.completed_at`, `UserEntry.processing_completed_at`, `OWNS.last_accessed`, `ENROLLED_IN.target_completion`, `User.feedback_updated_at` | shift: America/Vancouver → UTC |
| `+07` — offset-less string written at UTC+7 | 6 | `User.created_at` ×3 and `User.updated_at` ×3, 2026-02-01..06 | shift: +07:00 → UTC |
| `L-nat` — native `Z` holding the laptop's wall clock | 125 | Cypher `datetime($now)` with `now = datetime.now().isoformat()`: EntryReport 3, Insight 20, Ku/PathStep `last_applied_date`/`last_reflected_date` 48, Notification 4, ProductivityAnalytics 2 (a node deleted since, 2026-10-22: its figures are derived at read), RevisedExercise 2, SearchEvent 41, SHARES_WITH 1, SUBMITTED_TO_GROUP 2, UserEntry.updated_at 2 | shift: America/Vancouver → UTC |
| `UTC-naive` — offset-less string holding UTC | 20 | 10 OWNS edges × `created_at`/`last_accessed`, from a 2026-07 backfill's `toString(localdatetime())` (millisecond precision) | leave |
| True UTC, native | 5,410 | Cypher `datetime()` (millisecond precision: bulk upsert's `updated_at`, content and chunk stamps, embedding stamps, IngestionMetadata…) and aware Python params (microseconds: AuthEvent, Session, ConversationSession/Turn, VIEWED, IN_PROGRESS, Group and MEMBER_OF from the enrollment handler); 990 chunk `embedding_updated_at` carry zone id `UTC` (driver carry-forward) | leave |
| True UTC, string | 11 | Server `toString(datetime())` `…Z` (ingest `created_at` on Ku, PathStep and the six templates) and aware `+00:00` (`User.last_active_at`) | leave |
| Local midnight from a date-only path | 2 | `HabitCompletion.completed_at` and `Habit.last_completed`, `2026-09-04T00:00:00` (R6 as amended) | shift: America/Vancouver → UTC |
| Authored | 12 | Authored days `2026-03-29T00:00:00Z` (11), the authored `+07:00` `EXACERBATED_BY.observed_at` (1) | leave (R6) |

Writers added or changed after the census (§ Standing conventions, "A new stamp"), for PR 4's
rule table:

- `Insight.expires_at` (PR 1): `InsightStore.create_insight` stores it through
  `datetime($expires_at)` from `PersistedInsight.expires_at.isoformat()`, beside `created_at` —
  a native; a naive value (`with_default_expiry`, today's only producer, which nothing calls) is
  `L-nat` like `Insight.created_at`, an aware one true UTC. 0 values stored.
- `Event.rescheduled_at` (PR 1, a new property): `EventsCoreService.update_event` stamps
  `now_utc()` when an update moves `event_date`, stored through the mapper as a `+00:00`
  string — true UTC, leave.
- `SHARED_WITH_GROUP.shared_at` (0 values at the census; the first written 2026-09-28 by a group
  share): `SharingBackend.create_group_share` stores `datetime($shared_at)` from the service's
  naive `datetime.now().isoformat()` — `L-nat`, microseconds, shift.
- JSON-nested stamps the census listed with no rows hold rows (PR 4's census, 2026-09-28):
  `UserEntry.metadata.activity_extraction.extraction_started_at` / `…_completed_at` (23 each),
  `Task.knowledge_inference_metadata.inference_timestamp` (75), and the period's copy in
  `ActivityReport.metadata` (`period_end`, `data_cutoff`, `review_date`, 1 each). No code reads
  any of them: diagnostic, left (R6).

- **Precision identifies native writers where shape cannot.** Cypher `datetime()` has millisecond
  precision; a Python parameter carries microseconds. A microsecond native is local-as-UTC only if
  its writer was naive *when it wrote*: every aware writer adopted `datetime.now(UTC)` before its
  oldest stored row (VIEWED and IN_PROGRESS since `94d63c3cd`, 2026-03-30; the oldest VIEWED row is
  2026-04-03).
- **Paired stamps confirm the offset.** 31 of 31 nodes with a naive `created_at` and a server
  `embedding_updated_at` written in the same moment read exactly +7.00 h apart.
  `Notification.created_at` 07:24:39.03Z sits 0.3 s after `ActivityReport.created_at` 07:24:38.72
  (one generation); `Ku.last_reflected_date` 13:53:14.83Z pairs with
  `APPLIES_KNOWLEDGE.grounded_at` 20:53:14.81Z.
- **Zone history.** Git author offsets are `+0700` through `eed1fd5fd` (2026-03-27 17:49 +0700)
  and `-0700` from `d65f4a529` (2026-03-27 05:43 −0700); `/etc/localtime` was relinked to
  America/Vancouver on 2026-03-27 at 05:34 −0700. No naive stamp is dated between 2026-03-08 and
  2026-03-28.
- **DST.** No stored stamp falls in PST or the 2026-03-08 gap; America/Vancouver is permanent
  UTC−7 from 2026-11-01 (tzdata 2026.3, confirmed in Python, `zdump` and AuraDB).
- AuraDB holds a dump/load of the sandbox graph (cutover 2026-08-15), so pre-cutover stamps keep
  the laptop's digits.

### Columns that already mix clocks

`updated_at` on Task, Goal, Habit, Choice, Event, Principle, Ku, Interaction and User mixes `L-str`
with true-UTC natives (bulk upsert's `updated_at = datetime()` on re-ingest; `datetime()` on
password changes and on interaction status); Ku and PathStep `created_at` mix `L-str` with `…Z`
strings (ingest's server stamp, and on PathStep also authored days); `EntryReport.updated_at` holds one `L-nat` and one server value. A stamp-to-stamp read
over these compares values 7 h apart today — which is why the migration classifies rows, not
properties (R3). `UserEntry.updated_at` mixes two shapes on one clock (`L-str`, `L-nat`).

### Live defects

**Wrong on any host** (CI included — CI runs UTC):

- `GET /api/insights/active` raises `TypeError` on every active insight: `PersistedInsight.from_dict`
  keeps a neo4j `DateTime`, and `priority_score` subtracts it from naive `datetime.now()`
  (reproduced on the three live rows).
- Principle embodiment rates are always 0: `CrossDomainQueryService.get_embodiment_rates_7d` binds
  a naive `datetime` raw, the driver sends a LOCAL DATETIME, and `datetime(hc.completed_at) >=
  $cutoff` is null (reproduced: zoned ≥ local is null).
- "Upcoming events applying knowledge" is always empty:
  `PsApplicationDiscoveryService.find_events_applying_knowledge` filters `n.start_time >=
  datetime()`, and `start_time` is a LOCAL TIME.
- `EventsBackend.get_stats_for_user`'s "today" is always 0: it matches a date against the LOCAL
  TIME `start_time`, not `event_date`.
- `EventsBackend.count_recent_reschedules` reads `rescheduled_at`, which nothing writes.
- Completing or deleting `goal.self-reflection-beginner` (an authored `…Z` `created_at`) raises
  after the write in `GoalsCoreService` (`datetime.now() - goal.created_at`), losing
  `GoalAchieved` / `GoalAbandoned`.

**Wrong on a host west of UTC:**

- The activity-report generation cooldown never fires
  (`ActivityReportGeneratorBackend.check_cooldown`).
- Relative times: a naive stamp takes `format_relative_time`'s `TypeError` fallback (an absolute
  date); an `L-nat` share reads "7h ago".
- Cypher `date()` is the UTC day, so from 17:00 local `TasksBackend.get_stats_for_user` counts a task
  due today as overdue, `HabitsBackend.get_active_habits_prioritized` sorts a habit done today as
  streak-at-risk, and `LifePathBackend.record_alignment_snapshot` files the evening's snapshot under
  tomorrow.
- Windows against `datetime()` drop `L` stamps 7 h early: the Choice and Task analytics windows, and
  the SearchEvent and Interaction retention prunes.
- Substance decay ages every stamp 7 h (`curriculum._naive_local` runs `astimezone()` on `L-nat`
  values).
- Embedding drift checks miss an edit made within 7 h of an embed (`embedding_updated_at` is server
  UTC, `datetime(n.updated_at)` reads an `L-str` as UTC) — in `generate_embeddings_batch.py --stale`
  and in the hash-stamping backfill, which stamped current hashes onto such vectors, so `--audit`
  cannot see them.
- The forms default-audience backfill (`forms_backends.py`) compares `MEMBER_OF.joined_at` with
  `datetime(fs.created_at)` on an `L-str`. Both stored `joined_at` rows are true UTC (the enrollment
  handler, and a one-off script); its other writer, `GroupService.add_member`, writes local-as-UTC.

### Python

- The parse boundary returns naive for an offset-less string and aware for an offset string or a
  native, so a mixed column yields both, and naive-versus-aware arithmetic raises. Most such sites
  are latent (no live caller, or no mixed data yet); the live ones are listed above.
- Six helpers, in two camps, disagree on what naive means: `parse_iso_utc`, `report_periods.as_naive_utc`
  and `ingestion/status_transitions._as_datetime` treat it as UTC (the last two also strip an aware
  value to naive UTC); `curriculum._naive_local`, `goals_progress_service._parse_progress_date` and
  `_spawn_orchestrator._model_clock` convert aware values to local time. Each is consistent only with
  the cohort it was written against — `status_transitions` then subtracts its UTC-naive `created_at`
  from a local-naive completion moment.

### Calendar

- About 480 calendar sites use the host's local day (`date.today()`, `datetime.now().date()`) —
  right on this laptop, wrong on any UTC host — and about a dozen Cypher sites use `date()`, the UTC
  day.
- `UserPreferences.timezone` is dead: free text written by `settings_routes.py`, read only for
  display, `"UTC"` for all six users.
- Day-of-an-instant reads (`[:10]`, `.date()`, `split("T")`, Cypher `left(toString(x), 10)`,
  `find_by_date_range` on an instant field) yield the local day today **only because** stamps hold
  the local wall clock; after migration they would yield the UTC day unless routed through the zone
  (PR 3). The same holds for every display of an instant.
- A 24-hour `.days` used as a calendar-day count (habit due and streak logic, the habits planning
  service) is wrong whatever the clock.

### Instruments

- `uv run ruff check --select DTZ core adapters ui` on 2026-09-27: 258 `DTZ005` (naive `now()`),
  208 `DTZ011` (`date.today()`), 5 `DTZ001`, 4 `DTZ901`, 3 `DTZ007`. `DTZ` sees only calls: 50
  uncalled `datetime.now` references (47 `default_factory=datetime.now`, and the Habit, Event and
  Choice completion clocks in `completion_stamp._STAMP_SPECS`) and 7 uncalled `date.today`
  references (the Task and Goal completion stamps in `_STAMP_SPECS`, request-model default factories,
  a validation rule, an Askesis query-tool default) need an AST check.
- CI runners and the Neo4j testcontainer run UTC, and nothing sets `TZ`: a test of this defect must
  force a non-UTC zone (`monkeypatch.setenv("TZ", "America/Vancouver")` + `time.tzset()`, both
  restored after) or it passes with and without the fix.
  `tests/integration/test_created_at_window_coercion.py` seeds `+00:00` strings that no writer
  produces for those properties, which is why it passes while the live cooldown never fires.

---

## Migration contract (PR 4)

`scripts/migrations/utc_instants_2026_10.py` — a census by default; `--confirm HASH` writes;
`--verify` checks; `--revert` undoes, in the deploy sitting only. Its rule table is `RULES` (and
`JSON_RULES` for nested stamps); Mike's rulings on single rows are `RULINGS`.

**Shape alone cannot tell a migrated stamp from an unmigrated one.** R5 keeps each value's shape, so
an `L-str` whose digits have moved to UTC is still an offset-less string, and every stamp the pinned
code writes after the cutover looks the same. A classifier re-run after the migration would shift
those values again, and a census by shape can never read 0. The migration's state is therefore held
outside the values: an immutable manifest, one transaction, and a durable applied record.

1. **Classify every stored stamp** — every node and relationship property holding a temporal or an
   ISO-datetime string, and every JSON-nested stamp that code reads as an instant — by a named rule
   keyed on (label or edge type, property, writer), with shape, sub-second precision and date as
   cross-checks against the writer table, re-verified at PR 4. A laptop-clock stamp is read in the
   zone the zone history gives its date, strings and natives alike: before 2026-03-27 at +07:00;
   from 2026-03-28 in America/Vancouver; on 2026-03-27, stop. As measured on 2026-09-27:
   - `L-str`: an offset-less string from a naive writer — microsecond `datetime.now()` stamps, and
     the whole-second local bounds some writers produce (a calendar period's `period_start`, a
     date-only path's midnight) → UTC, written back offset-less (R5).
   - `+07`: the same, dated before 2026-03-27.
   - `L-nat`: a native from a writer that was naive when it wrote (`datetime($now)` with
     `now = datetime.now().isoformat()`) → UTC, native.
   - **A property with more than one writer** is classified row by row, and only by provenance that
     does not depend on the value's clock: its shape or precision where the writers differ in them
     (a string writer beside a native one; a millisecond server writer beside a microsecond Python
     one), a target only one writer reaches, or a paired stamp written in the same moment. For
     `MEMBER_OF.joined_at` both writers write microsecond natives and both reach a default group
     (the enrollment handler, aware; `GroupService.add_member`, naive — a teacher adding a member to
     an owned default group): a non-default-group row is `add_member`'s, and a default-group row is
     the handler's only when a stamp the enrollment wrote in the same moment pairs with it (its
     `IN_PROGRESS` stamp, or the default group's `created_at` when the handler created the group).
     A row no provenance settles stops the run for Mike's ruling.
   - `JSON`: a stamp nested in a JSON property that code reads as an instant
     (`Goal.progress_history[].date`, which the activity report tests against its window; 0 entries
     today) → the same rules, rewriting the digits inside the JSON value. The manifest holds **one
     row per containing property** — its whole old and new JSON value, every nested stamp
     transformed — with the per-path changes kept beside it for audit; per-path rows on one property
     would each find the value already changed and roll the run back.
   - **leave:** millisecond natives and `…Z` strings from Cypher; natives and strings from aware
     writers; the `UTC-naive` OWNS rows; authored days and offsets; diagnostic JSON-nested stamps
     no code compares; zone-id `UTC` natives; `date` strings and LOCAL TIMEs (calendar values).
2. **An unclassified row stops the run** (exit 2, before and regardless of `--confirm`) and is
   listed: a property or writer missing from the table; a laptop-clock stamp dated 2026-03-27; a
   mixed-writer property without a discriminator; a millisecond native on a property where
   precision is the only discriminator between a naive Python writer and Cypher `datetime()` (a
   Python stamp lands on a whole millisecond one time in a thousand) — unless a paired stamp written
   in the same moment settles it; a JSON-nested stamp not classified as read or diagnostic; a
   timestamp-shaped string in a form the classifier does not read (a comma for the decimal point, an
   offset without its colon), a list holding stamps, or a relationship's JSON holding stamps; and a shift candidate on a property stamped "now" (`created_at`, `updated_at`, the
   other `*_at` stamps) whose digits are later than the laptop's wall clock at the census — a
   UTC-clock process wrote it. (A still-open period's future `period_end` is expected, not a stop.)
   The script computes that wall clock explicitly (`datetime.now(ZoneInfo("America/Vancouver"))`):
   it runs pinned itself.
3. **The census writes an immutable manifest** — one row per property value to shift: a durable key (a node's
   `uid` — the one uid-less node the census keyed, `ProductivityAnalytics` by its `user_uid`, was
   deleted 2026-10-22 and that key with it; a relationship's start `uid`, type and end `uid` — never an element id, which
   Neo4j guarantees only within one transaction), property or JSON path, the value's shape, old value, new
   value, rule — and prints
   per-rule counts with samples (old → new) for Mike's OK. With the app stopped, the manifest is the
   whole of the work. A key that does not resolve to exactly one element (a node without a `uid`, two
   relationships between the same pair) stops the census and is listed. The manifest is written
   outside the tracked tree and kept for `--verify` and `--revert`; the census prints its hash, and
   `--confirm` is given that hash and refuses a manifest that does not match — the manifest Mike
   approved is the one applied. The default directory is `~/.local/state/skuel/utc_instants_2026_10/`
   (`--manifest-dir` moves it); the manifest also records the graph's URI, and `--confirm` refuses
   a manifest taken on another graph.
4. **`--confirm` applies that manifest and nothing else, in one transaction.** An `UNWIND $rows`
   statement per group of rows (one label or relationship type, one property, one shape) binds typed
   values — a driver DateTime for a native, a string for a string (R5) — sets each property where it
   still equals `$old` (a native also by its `toString`), and returns the rows that did not match;
   any unmatched row rolls the transaction back and is listed as a conflict, never re-derived. The
   same transaction writes a **durable applied record** (`:MigrationRecord`, `NeoLabel.MIGRATION_RECORD`:
   the migration's name, the manifest's hash, per-rule counts, and its state, `applied`). The census
   never reads that node: it is the migration's state, not part of the corpus. About 1,230 values fit one transaction (raise
   its ceiling with `neo4j_query_timeout` if needed). A run in the wrong state is **refused**
   (non-zero exit, nothing written): a census or `--confirm` while the record's state is `applied`;
   `--revert` unless it is.
5. **`--verify`, in the deploy sitting right after `--confirm`:** every manifest row at its new value
   and the applied record in state `applied` — plus the **classification check**: the 31 nodes whose naive
   `created_at` and server `embedding_updated_at` were written together read 7.00 h apart before and
   about 0 h after. (Rows the app rewrites later are expected — as are manifest rows 309–310, the
   deleted `ProductivityAnalytics` stamps; `--verify` is not an arc-close check.)
6. **`--revert`** applies the same manifest new → old by compare-and-set and sets the record's state
   to `reverted`, in one transaction. It serves the deploy sitting: once the app has written
   on the PR 4 code, the fix goes forward — or the Aura snapshot is restored together with the
   pre-PR-4 code.
7. **Deploy, in one sitting — PR 4 is merged in it, not before:** stop the running app and any
   vault-sync or backfill script → take an Aura on-demand snapshot → check out the PR 4 branch →
   census (manifest; read-only, and the script is exempt from the guard) → Mike's OK with the counts
   → merge PR 4 and pull → `--confirm` with the approved hash → `--verify` → start the app. A census
   that stops leaves nothing merged: restart the app on the old code and fix the rules first — merged
   early, the guarded code could not open the unmigrated graph and the app would stay down. **No
   process that writes runs the PR 4 code against AuraDB before `--confirm`** (the read-only census
   from the branch is the one exception): its stamps are UTC digits in the
   offset-less shape, which a census cannot tell from the laptop's. PR 4 enforces it — the pinned
   code refuses to open a graph driver onto a graph that holds data unless the record exists, names
   this migration and is in state `applied` (a reverted graph is refused too; the migration script is
   the one exception), and a graph it opens empty (a fresh install, a test
   database) is stamped with the record at once, since it never held the old clock — and the ledger
   records PR 4 as merged **and deployed**.

---

## Choices — per PR

Each section stands alone for a fresh context: census before the first edit, re-verify every
symbol, and update the ledger row as the PR's last commit.

### PR 0 — Arc record (docs only)

This document; ADR-089 (and its skill back-link); the case file's status and trigger; the
deferred-work MOC line; INDEX rows.

**Acceptance:** merged; `./dev docs-links` and the skills validator are clean.

### PR 0b — The cloud runbook (docs only)

§ Running the arc in the cloud (the runner, its stop conditions, the PR 4 hand-off, the one-time
setup, both prompts); the **(laptop)** markers and the ledger's Laptop column; the process rules
added to § Standing conventions; the close row.

**Acceptance:** merged; the runner and kickoff prompts stand alone for a session that has only the
repository.

### PR 1 — Pre-flight: the defects that don't depend on the host zone

Scope — each of these is wrong on every host today:

- **Insights.** `PersistedInsight.from_dict` converts native temporals (`convert_neo4j_datetime`)
  for every stamp field, and `priority_score` measures an age between two aware values, so it
  cannot raise. The same writer stores `expires_at` as the literal string `"datetime('…')"`
  (`insight_store`; latent — no row has one): fix it.
- **Raw temporal parameters.** The embodiment cutoff crosses the driver as an ISO string compared
  through `datetime($cutoff)` (`HabitCompletion.completed_at` is an instant, R6 as amended). Sweep
  every backend and service for a `datetime` or `date` passed raw as a query parameter (the executor
  passes parameters unconverted); the census also found the prerequisite-chain filter in
  `domain_queries.py` comparing string `valid_from`/`valid_until` with a raw parameter (latent).
- **Event days.** "Upcoming" and the "today" stat read `event_date` (a calendar value) against a
  `$today` parameter; a LOCAL TIME `start_time` is never compared with a DateTime.
- **`count_recent_reschedules`.** `rescheduled_at` has no writer: delete the read with its protocol
  member and consumers, or register the intended writer — decided from a census of consumers.
- **Goal events.** `actual_duration_days` and `days_active` are computed without raising on an aware
  `created_at`. This PR introduces `as_utc()` in `timestamp_helpers` — an instant as aware UTC: an
  aware value converted, a naive one read in the process's local zone (`naive.astimezone(UTC)` —
  the laptop's zone on the laptop, UTC in CI and the cloud; never a hard-coded America/Vancouver).
  PR 3 replaces that reading with `STORED_INSTANT_CLOCK`, so from PR 4 a naive value reads as UTC
  whatever the process zone. PRs 5–6 adopt `as_utc` everywhere.

**Acceptance:** an integration test serves `GET /api/insights/active` over an insight with a native
`created_at` (200; red before the fix); an integration test seeds a habit completion inside the
window and reads a non-zero embodiment rate (red before); an event dated today counts in the "today"
stat; a unit test completes a goal whose `created_at` is aware. **(laptop)** `/api/insights/active`
returns the live insights.

**Left by PR 1 for the rows after it:**

- `tests/helpers/forced_zone.py` — `with forced_zone("America/Vancouver"):` sets `TZ`, calls
  `time.tzset()`, and restores both; the forced-zone tests of later rows use it.
- A comparison parameter crosses the driver as an ISO string read through `datetime()` / `date()`.
  The sweep found three raw ones: the embodiment cutoff and the prerequisite chain's `as_of_date`
  (both fixed), and the vault sweep's `retired_before` — the graph's own clock read back aware,
  compared with a server `datetime()` stamp: correct on any host and under the pin, left as is.
- For the censuses of PR 2b and PR 8: the `$today` of the events "today" stat and of "upcoming
  events applying knowledge" is `date.today()` (a calendar site); the embodiment cutoff and
  `build_simple_prerequisite_chain`'s default `as_of_date` are naive `datetime.now()` on the stored
  clock (hand-built parameters).
- `rescheduled_at` got its writer (its one consumer, the rescheduling-pattern handler, is live):
  `update_event` stamps `now_utc()` in the write that moves `event_date` (§ Stored instants).
- Cloud environment: the container runs as root, so
  `test_ignored_file_classification.py::…::test_unreadable_file_tags_file_io_not_parsing` fails
  there (root reads a mode-000 file); with root's permission bypass dropped —
  `setpriv --bounding-set=-dac_override,-dac_read_search --inh-caps=-dac_override,-dac_read_search ./dev test-unit`
  — the whole unit suite passes, as in CI. The full integration suite under `-n 2 --dist loadfile`
  shows order-dependent failures in four files on `main` that pass serially; CI runs the tier
  serially (`uv run pytest tests/integration/ -x`), so verify it serially.

### PR 2a — Whose zone: `SKUEL_TIMEZONE`, the user's choice, the request's zone

Scope:

- `SKUEL_TIMEZONE` in config, validated with `zoneinfo.ZoneInfo` at boot (an unknown name refuses
  to boot), default `America/Vancouver`; documented with the other `.env` settings.
- `UserPreferences.timezone` becomes `str | None` (None follows the default), validated against
  `zoneinfo.available_timezones()` at the settings door and at DTO parse. `"UTC"` is hard-coded as
  the default in five places — `User` (`user.py`), `UserPreferencesDTO` and its `from_dict`
  (`user_dto.py`), the request model (`user_request.py`) and the settings save
  (`settings_routes.py`): each becomes None, and an empty choice saves as None. The Settings field
  becomes a list with a "SKUEL default (<the configured `SKUEL_TIMEZONE`>)" entry — its label built
  from the validated setting, never hard-coded — plus a **"Use this device's time zone"** button that selects the browser's `Intl.DateTimeFormat().resolvedOptions().timeZone`; the
  server validates what is posted.
- A script clears the six stored `"UTC"` values — `user_system`, `user_linguistic76`,
  `user_iw_test`, `user_admin`, `user_vault_watcher`, `user_uxsmoke` (read-only census, 2026-09-27)
  — keyed by uid, never by value, since after this PR `"UTC"` can be a real choice. Its census lists
  the users whose stored value is `"UTC"` and stops unless they are exactly these six; its write sets
  each to null (one write, Mike's OK with the count). **The clear is a gate:** PR 2b does not start
  until Mike reports it done — PR 2b makes every calendar site follow the stored zone, and an
  uncleared `"UTC"` would move his evenings onto tomorrow.
- Zone resolution: middleware sets a request-scoped current zone (`auth_state_var`'s pattern for the
  context variable) from the signed-in user's choice **read from the graph on each request** — for
  example through the session-validation round trip the middleware already makes — never mirrored
  into the cookie session, so a change in Settings reaches every device at once; else the default. A
  function resolves a named user's zone for work outside a request.
- Zone helpers in `timestamp_helpers` that take the zone: today in a zone, now in a zone,
  `local_day_bounds(day, zone)` (UTC instants), the day of an instant in a zone. The module's
  host-clock day helpers (`today()`, `days_until`, `days_since`, `is_overdue`, `is_today`) are
  replaced in PR 2b; no calendar site moves here.

**Acceptance:** an invalid name is refused at the settings door; a freshly registered user follows
`SKUEL_TIMEZONE`; an integration test resolves a Bangkok user's request to Asia/Bangkok; boot
refuses `SKUEL_TIMEZONE=Mars/Olympus`; the preference-clearing script's census and write are tested
against the testcontainer. **(laptop)** the script clears the six stored values (Mike's OK with the
count); Settings lists zones, and in a browser emulating Asia/Bangkok "Use this device's time zone"
selects Asia/Bangkok and saves; the page at 375 px.

**Left by PR 2a for the rows after it:**

- **Whose zone** is `core/utils/zone_context.py`: `current_zone()` is the request's zone, set by
  `AuthContextMiddleware` for every HTTP request (the signed-in user's choice, else the default;
  anonymous, exempt-path and WebSocket work gets the default) and the app default outside a
  request; `default_zone()` builds `SKUEL_TIMEZONE` (read at call time through
  `configured_zone_name()`, which `ApplicationConfig.timezone` also reads at boot); `zone_for(choice)`
  resolves a stored choice (a name zoneinfo does not list follows the default, with a warning);
  `validated_zone_name` is the strict check the doors use; `zone_names()` is the valid set —
  zoneinfo's names minus the host alias `localtime`. **Outside a request**,
  `UserService.get_user_zone(uid)` → `Result[ZoneInfo]` is the named user's zone (the vault
  owner's, a report's user's).
- **The zone helpers** in `timestamp_helpers` take the zone: `today_in(zone)`, `now_in(zone)`,
  `day_of(instant, zone)` (reads a naive value through `as_utc`, so PR 3's `STORED_INSTANT_CLOCK`
  reaches it) and `local_day_bounds(day, zone)` → `(start, end)`, aware UTC, half-open. The
  host-clock day helpers (`today()`, `days_until`, `days_since`, `is_overdue`, `is_today`) are
  untouched, for PR 2b to replace.
- **Test craft:** a unit test simulates a request with `current_zone_var.set(ZoneInfo(...))`
  (reset in `finally`) and pins the default with `monkeypatch.delenv("SKUEL_TIMEZONE")`; a user's
  zone is set through `UserService.update_preferences(uid, {"timezone": …})`, the Settings door's
  writer; `tests/unit/utils/test_timestamp_helpers.py` freezes the clock by patching a
  `datetime` subclass into the module (`_FrozenClock`), and
  `tests/integration/test_request_zone_resolution.py` drives the real middleware over the
  testcontainer through `httpx.ASGITransport`, on the test's own event loop.
- **Settings** is one HTMX form: the five section forms had no submit of their own and "Save All
  Changes" named a form that did not exist, so the button posted nothing. The list's empty entry
  ("SKUEL default (…)", built from `default_zone()`) saves as no choice. A sixth hard-coded
  `"UTC"` sat in the page itself (`prefs.get("timezone", "UTC")`); the list replaced it.
- **The clear** is `scripts/migrations/clear_unchosen_utc_timezone_2026_09.py` (census by
  default; `--confirm` writes). The zone lives inside the User node's `preferences` JSON string,
  so the script compares and rewrites that whole string, in one transaction. Mike runs it
  **before** choosing a zone in Settings: a changed value among the six stops the census, which
  then waits for his ruling. PR 2b waits for it.

### PR 2b — Calendar sites ask the zone

Scope:

- Every calendar "today" moves to the zone helpers — the current zone in a request, the named user's
  zone outside one (the vault reconciler's and line reconciliation's `✅` dates, daily-note uids,
  report-period tokens): every called `date.today()` and `datetime.now().date()`; every **uncalled**
  `date.today` reference — the Task and Goal completion stamps in `completion_stamp._STAMP_SPECS`
  (the stamp factory takes the user's zone, and the guard builder passes it), the request-model
  default factories (`goal_request.py`, `principle_request.py`), the validation rule and the Askesis
  query-tool default; and the host-clock day helpers in `timestamp_helpers`.
- Every Cypher "today" `date()` becomes a `$today` parameter. A 24-hour `.days` used as a
  calendar-day count becomes a difference of days in the zone.
- **The type rule:** a stored `datetime` field is an instant; a calendar value is a `date` or a LOCAL
  TIME. The census lists every stored `datetime` field and confirms each is an instant, retyping any
  that holds a day (as measured, none does — the habit completion stamps are instants, R6).
- **Every `datetime.now()` is classified here** — an instant (left for PRs 5–8) or a local wall time
  compared with calendar values (event start and end times, "next free slot",
  `Event.start_datetime`), which moves to now-in-the-zone. And every day widened to a moment
  (`datetime.combine(day, …)` used as an instant — `completion_moment` feeding the Task and Goal
  completion events, a calendar period's bounds) goes through `local_day_bounds(day, zone)`: neutral
  before the pin, correct under it. Under the pin a missed wall-time or widening site reads seven
  hours off.
- `DTZ011` is enabled over `core/`, `adapters/`, `ui/`, exempting only the lines in
  `timestamp_helpers` that read a zone. If the census shows the PR too large for one context, split
  it by tree (models and services / adapters and ui).

Neutral on the laptop for users on the default; fixes the evening `date()` defects.

**Acceptance:** `DTZ011` and an AST check for uncalled `date.today` references read 0 outside the
zone-reading lines; the PR lists each remaining `DTZ005` site as an instant. A forced-zone
integration test: the process at TZ=UTC and the clock at 02:00Z (19:00 the previous day in
Vancouver) — for a user on the default, today is the Vancouver day, a task due that day is not
overdue in `TasksBackend.get_stats_for_user`, and a habit done that day is not streak-at-risk; for a
user on Asia/Bangkok at 18:00Z, today is the next day. **(laptop)** After 17:00 local, the task
stats' overdue count agrees with the Today page.

**Split by tree (2b1's census, 2026-09-27).** About 215 calendar "today" sites, 253 `DTZ005`
calls to classify, 73 `.days`, 40 `datetime.combine` and three Cypher `date()` across some 150
files: too large for one context, so two sub-rows, each on its own branch
(`claude/utc-arc-pr-2b1`, `claude/utc-arc-pr-2b2`):

- **2b1 — models and services (`core/`).** Every calendar "today" in `core/` (178 `DTZ011`, two
  `datetime.now().date()`, the six uncalled `date.today`); the host-clock day helpers; the 24-hour
  `.days` day counts; every `datetime.now()` in `core/` classified; the widenings in `core/`; the
  type rule; the named user's zone (vault sync, report periods); `DTZ011` and the uncalled-reference
  check over `core/`; forced-zone unit tests. A signature it changes drags its callers in other
  trees (`resolve_report_period`'s three in `adapters/` and `ui/`).
- **2b2 — adapters and ui.** Every calendar "today" in `adapters/` and `ui/` (31 `DTZ011` —
  `calendar_ui`, `journals_routes` with the daily-note uid, `today_routes`, `advanced_routes`,
  `analytics_ui`, `analytics_summary_api`, `user_context_queries` (the MEGA-QUERY's and the standard
  query's `today`), `domain_queries`, `activity_backends`, `exercise_renderer`, `ui/calendar`,
  `ui/journals/chat_page`, `ui/patterns/generate_report` — and `ui/today/orchestrator`'s
  `datetime.now().date()`); the three Cypher `date()` as `$today` (`TasksBackend.get_stats_for_user`,
  `HabitsBackend.get_active_habits_prioritized`, `LifePathBackend.record_alignment_snapshot`); the 25
  `DTZ005`, three `.days` and three `datetime.combine` in those trees classified; `DTZ011` and the
  uncalled-reference check widened to `adapters/` and `ui/`; the UI skills' `date.today()` examples
  (`skuel-ui`, `ui-error-handling`); and this section's acceptance — the forced-zone integration test
  and the laptop check.

**Left by PR 2b1 for the rows after it:**

- **Today** is `today_in(current_zone())`; `today_in_current_zone()` (`core/utils/zone_context.py`)
  is the same read with no argument, for a default factory (the request models' date fields, the
  Askesis query tool's clock). A **wall time** compared with a calendar wall time (an event's start,
  a free slot, a client's `datetime-local` value) is `wall_clock_in(zone)` — naive, the zone's
  hands; the hour of day is `now_in(zone).hour`.
- **A named user's zone reaches deep code through a scope,** not a parameter: `zone_scope(zone)`
  sets the current zone for a block (tasks started inside inherit it; the previous zone comes back
  on exit). A vault sync runs under its vault's zone — the owner's (`get_user_zone`), or
  `SKUEL_TIMEZONE` for the content vault — whichever door started it, so the `✅` dates, line
  reconciliation's completion date and every guard stamp inside the ingest are the owner's day.
  Every context build (`build_user_context`, `build_rich_user_context`) runs under the context
  user's zone (`User.zone()`, fail-soft on an unparsed preferences blob), and the admin review
  orchestrator runs snapshot and report under the subject's — so 2b2's MEGA-QUERY `$today` read
  through `current_zone()` is the context user's day with no new parameter.
- **Stamps and widenings take the zone:** `status_transition_guard(entity_type, changes, *,
  zone)` (the chokepoints pass `current_zone()`), `completion_moment(stamp, zone)`,
  `resolve_report_period(token, now, zone)`. A day widened to a moment is
  `as_stored_clock(local_day_bounds(day, zone)[0])` — the day's first instant in the zone, read on
  the stored clock (the digits a naive stamp carries; `as_stored_clock` is `as_utc`'s inverse —
  2b1 named it `as_host_clock`, 3a renamed it), so it is neutral on the laptop and right under
  the pin. A period's last instant is the next day's
  start less a microsecond. `ReportPeriod.preceding_token()` reads the token, not `start.date()`;
  a `ReportPeriod` carries its user's `zone`, and `calendar_day(moment)` names the day a report
  states ("counted through", the report's heading, `ActivityReport.create(..., zone=)`'s title).
- **Left as they were, for PR 3:** the day-of-an-instant reads beside the moved "today"
  (`HabitCompletion.was_completed_today`'s `completed_at.date()`, the streak arithmetic's
  `last_completed.date()`, `Choice.is_deadline_past`'s `decision_deadline.date()`) read the stored
  digits' day — the zone's day on the laptop for a default user, the UTC day in CI.
  Only the 24-hour `.days` day counts were rewritten here, as `today_in(zone) - day_of(stamp, zone)`.
- **Tests:** `laptop_zone` (`tests/conftest.py`, opt-in) forces the host clock and the default
  zone to America/Vancouver — for a test whose expectations are the laptop's (a period's bounds at
  midnight, a widened date). A test of core's "today" compares with `today_in(current_zone())`,
  never `date.today()`: CI's host day and the default zone's day disagree from 00:00Z to 07:00Z.
  `faketime '2026-09-28 03:00:00' ./dev test-unit` (the `faketime` package; only the Python side
  is faked) finds a unit test that reads the host's day — the script-driven tests
  (`test_pre_merge_check`, `test_ci_gate_result_allowlist`, `test_skills_validator`,
  `test_logging_setup`) fail under it on `main` as well. The testcontainer does not start under
  `faketime`; the integration tier is probed on the real clock instead, both ways:
  `SKUEL_TIMEZONE=Asia/Bangkok` (the zone's day ahead of the host's) and `TZ=Asia/Bangkok` with
  the default (the host's ahead of the zone's — CI's 00:00Z–07:00Z), each in the hours the two
  days differ, against a `main` baseline run the same way.
- **Waiting on 2b2 and PR 3** (the probes' findings, none a failure with the default zone on a
  UTC or Vancouver host): `test_today_routes::…::test_today_is_allowed` fails when the zone is
  east of the host (the quick-add route checks `view_date` against the host's day, the task
  request against the zone's — 2b2); `test_event_calendar_day_reads` and the real-writer test in
  `test_habit_consistency_window` run under `laptop_zone` until 2b2 moves `EventsBackend`'s
  `$today` and PR 3 reads a stamp's day through the zone; `test_report_counters_from_writers`
  counts a reflection's calendar day against a window on the host clock (PR 3). On `main` too, a
  Bangkok host fails `test_date_range_string_coercion::…::test_overdue_stat_counts_string_past_due_date`
  (the task stats' Cypher `date()` — 2b2) and `test_insight_native_stamps::…::test_an_expiry_is_stored_as_a_native_and_honoured`.
- **Not a zone defect, left to whoever wires it:** the staged `get_behavioral_insights`
  (`tasks/_analytics_mixin.py`, PLANNED) reads `task.completed_at`, which `Task` does not have.

**Left by PR 2b2 for the rows after it:**

- **No Cypher computes "today" with `date()`.** The task stats' overdue
  (`TasksBackend.get_stats_for_user`), the streak-at-risk sort
  (`HabitsBackend.get_active_habits_prioritized`) and the snapshot day
  (`LifePathBackend.record_alignment_snapshot`) read `date($today)`. Every `$today` in `adapters/`
  — those three, the events "today" stat, `domain_queries`' due-soon and overdue builders, the
  MEGA-QUERY's and the standard context query's — is `today_in(current_zone())`, computed where
  the parameters are built: the request's zone, the context user's in a context build (it runs
  under `zone_scope`), `SKUEL_TIMEZONE` outside both.
- **The guards cover all three trees:** `DTZ011` (`"!{core,adapters,ui}/**"` under per-file-ignores;
  `tests/` and `scripts/` stay outside) and the uncalled-`date.today` AST check
  (`tests/unit/test_uncalled_clock_references.py`) read 0 over `core/`, `adapters/` and `ui/`.
- **The census (main `c22a807aa`):** the 31 `DTZ011` and the Today orchestrator's
  `datetime.now().date()` moved; no uncalled `date.today` was there. The 24 `DTZ005` left in
  `adapters/` and `ui/` are instants, for PRs 5–8: the report-period anchors (`activity_reports_ui`
  ×4, `ui/learning_loop/report.py`), `generated_at` / health `timestamp` stamps (`analytics_api` ×3,
  `transcription_api`), the `OWNS` / `updated_at` / `last_accessed` / `last_active_at` /
  `target_completion` / `submitted_at` / attendance writers (`_crud_mixin` ×3,
  `_user_entity_mixin`, `_user_entry_crud_mixin`, `bulk_upsert_backend`, `user_backend` ×2,
  `forms_backends`, `activity_backends`' `ATTENDS` upsert), the prerequisite chain's default
  `as_of_date`, the MEGA-QUERY window's default end, and the schema cache timer
  (`schema_service` ×3). Of the four `.days`, the Today heading's `(view_date - today).days` is a
  difference of two days, the insight snooze's is a request field, and the two Cypher
  `duration.between(...).days` measure elapsed time between instants; the one `datetime.combine`
  (the calendar's reschedule door) is a day and a LOCAL TIME the service splits back apart — none
  changed.
- **Left for PR 3, beside the moved "today":** `get_active_habits_prioritized`'s
  `date(datetime(h.last_completed))` and the Today orchestrator's `moment_is_on_day` (a Choice's
  `decision_deadline` / `decided_at`) read the stored digits' day. `test_habit_consistency_window`'s
  real-writer test keeps `laptop_zone` for PR 3; `test_event_calendar_day_reads` no longer needs it.
  The probe findings 2b1 left for 2b2 are gone: the quick-add route and
  `test_date_range_string_coercion`'s overdue stat read the zone's day on both sides. Two remain,
  on `main` as here: a Bangkok host fails
  `test_insight_native_stamps::…::test_an_expiry_is_stored_as_a_native_and_honoured` (a naive
  expiry stored as a native reads its local digits as UTC — the stored clock, PR 4), and a Bangkok
  zone on a Vancouver host fails
  `test_report_counters_from_writers::test_principle_reflection_door_counts_as_reviewed` (PR 3).
- **Test craft:** `tests/integration/test_calendar_today_in_zone.py` freezes the zone helpers'
  clock at an hour of the testcontainer's own UTC date (`RETURN date()`), so a query still reading
  the database's `date()` is red whatever hour the suite runs; a named user's read runs under
  `zone_scope(await users.get_user_zone(uid))`. A test of an `adapters/` or `ui/` "today" compares
  with `today_in(current_zone())`. The unit suite passes under `faketime` at 03:00Z (the host's day
  ahead) and at 20:00Z with `SKUEL_TIMEZONE=Asia/Bangkok` (the zone's ahead), and the integration
  suite on the real clock both ways (`TZ=Asia/Bangkok`; `TZ=America/Vancouver
  SKUEL_TIMEZONE=Asia/Bangkok`).

### PR 3 — The edges read the stored clock through one constant (neutral)

Scope: `STORED_INSTANT_CLOCK` in `timestamp_helpers` names how an offset-less stored stamp is read —
the laptop's zone until PR 4. Through helpers and fragment builders that read it:

- **Display** of an instant, absolute and relative (`format_relative_time`, `format_date` callers,
  `strftime` / `[:10]` of stamps in `ui/` and `core/`). Before PR 4 the helpers reproduce today's
  output exactly — a native's digits as stored, and `format_relative_time`'s fallback for a naive
  value — so this PR is a refactor; from PR 4 they render in the current zone.
- **The day of an instant** (Python `.date()`, `[:10]`, `split("T")`; Cypher `left(toString(x), 10)`,
  `date(datetime(x))`, and `find_by_date_range` on a `datetime` field): the stored digits' day before
  PR 4, the day in the zone from it.
- **Local-period bounds compared with stamps** — report periods, the MEGA-QUERY window, journal
  ranges, life-path momentum, habit completion counts.
- **`as_utc()`** reads a naive value in `STORED_INSTANT_CLOCK`, not the process zone — so a forced-
  zone test after PR 4 still reads a migrated naive value as UTC.
- **Client doors:** every place a client supplies an offset-less datetime — the request-model
  `datetime` fields (JSON and HTMX forms alike; e.g. `ChoiceRequest.decision_deadline` through the
  generated `datetime-local` widget) and the ingestion preparer's authored `created_at`
  (`_canonical_created_at` reads a naive value as UTC today) — reads it in the current zone (the vault
  owner's at ingest; `SKUEL_TIMEZONE` for the content vault) and stores it in the stored clock: the
  laptop's wall clock before PR 4 (unchanged for requests; a fix for ingest), UTC from it. No door
  writes a local stamp into the migrated corpus between PR 4 and PR 8. The census lists every
  request-model `datetime` field.

**Acceptance:** unit tests pin each helper under both values of the constant; a snapshot test
renders the GradeBook, Shared, notifications and an activity report from one seeded testcontainer
graph with the clock frozen, and matches golden files captured on the PR's parent commit; the PR
records the grep that finds no display or day-slice site bypassing the helpers; a forced-zone test
of the ingest door. **(laptop)** the same pages read right on `main` for linguistic76.

**Split by kind (3a's census, 2026-09-27).** Some 150 sites of five kinds — about 35 displays,
45 Python day-of reads, a dozen Cypher day-slices on instants, the period bounds, the client doors —
and the golden-file rig: too large for one context, so two sub-rows, each on its own branch
(`claude/utc-arc-pr-3a`, `claude/utc-arc-pr-3b`):

- **3a — the constant and every display.** `STORED_INSTANT_CLOCK`; `as_utc` and the widening
  helper read it; the display helpers; every display of an instant in `ui/`, `core/` and
  `adapters/`; the golden-file test; the helper unit tests under both values of the constant; the
  display grep.
- **3b — days, bounds and doors.** The day of an instant (Python `.date()` / `[:10]` /
  `split("T")`, Cypher `left(toString(x), 10)` / `date(datetime(x))`, `find_by_date_range` on a
  `datetime` field); the local-period bounds compared with stamps; the client doors and the
  forced-zone test of the ingest door; the day-slice grep; the laptop check.

**Left by PR 3a for the rows after it:**

- **The stored clock** is `STORED_INSTANT_CLOCK` in `timestamp_helpers`: `None` — the host's
  zone — until PR 4 assigns `UTC`. `as_utc` reads a naive value in it, and `as_stored_clock` (2b1's
  `as_host_clock`, every caller renamed) is its inverse, the form a day widened to a moment takes.
  PR 4's flip is that one assignment; the unit tests pin every helper under both values
  (`stored_clock_utc`, `tests/unit/utils/test_timestamp_helpers.py`).
- **Display** goes through three helpers. `shown_in(instant, zone)` is the naive wall clock shown
  — behind `format_date`, `CardGenerator`'s datetimes, the report download's dates and the
  insight markdown's "Generated on". `age_of(instant)` is the relative label's age: `None` for a
  naive stamp before the cutover, which `format_relative_time` then shows by its date, as it did.
  `parse_stamp(value)` reads every stored shape, and a date-only string is a `date`, never its
  midnight. Before the cutover `shown_in` shows an **aware** stamp as stored — its own digits, as
  the pages did, since the `L-nat` natives carry the host's wall clock labelled UTC — and reads a
  **naive** one in the host's zone, shown in the zone: the stored digits on the laptop for a user
  on the default, the zone's clock on a UTC host or for a Bangkok user. A display of the current
  moment ("Generated", a form response's default title) is `now_in(current_zone())`.
- **The day of an instant is not a display.** `day_of` (2a) reads an aware value as the instant
  it names in every era, while `shown_in` holds a stored native's digits until PR 4 — so before
  PR 4 an `L-nat` native's `day_of` is its digits' day moved seven hours back. For a naive stamp
  the two agree, and on the laptop for a default user `day_of` is the stored digits' day. 3b
  routes each day-of read through `day_of` and names any that reads a native (the report page's
  "counted through" already reads `period.calendar_day`, on a naive `data_cutoff`).
- **The golden files** (`tests/integration/test_stored_instant_display_golden.py`, captured
  into `tests/integration/golden/stored_instant_display/` on 3a's parent, main `6db273cab`, in a
  worktree of `origin/main`) render the GradeBook, the recipient's card, the exchange thread,
  the Shared page, the notifications and an activity report; they read, for instance, a share as
  "14h ago" seven hours past its age. 3b runs the test unchanged. PR 4 regenerates them
  (`SKUEL_UPDATE_GOLDEN=1`) — the diff is the record of what the cutover shows differently —
  once it has decided how the test seeds under the pin: it forces the laptop's zone
  (`laptop_zone`), while the migrated corpus's digits are UTC.
- **Test craft:** `time-machine` (dev group) freezes the whole process's clock, the writers'
  default factories included. Give `time_machine.travel` a timestamp
  (`datetime(..., tzinfo=UTC).timestamp()`): an aware destination also sets `TZ` to its zone,
  which undoes `laptop_zone`. A display test that hand-builds a naive stamp holds the laptop's
  expectations and opts into `laptop_zone` — a UTC host reads the stamp as UTC and shows it in
  Vancouver. The unit suite passes under `TZ=UTC`, on the laptop, and with
  `SKUEL_TIMEZONE=Asia/Bangkok`.
- **Left as they are:** the device page's session times say "UTC" and show UTC, right in every
  era; the calendar grid's times are calendar wall times; the `datetime.now().strftime` machine
  ids (insight and pattern ids, learning-path uids) are instants for PR 8; the exchange thread's
  sort (`parse_iso_utc`) is a comparison, for PR 5. One display's text changed: the admin user
  page shows Created and Last Login as `%Y-%m-%d %H:%M`, not the raw ISO string.

**Left by PR 3b for the rows after it:**

- **The day of an instant** is `day_of(instant, zone)` in Python, and its hour `hour_of(instant,
  zone)`. The hour reads (a completion's time of day, the batch pattern's "end of day", the
  attendance and habit-timing histograms, a reflection's time of day) read the local clock only
  because stamps held it, like the days, so they moved with them. Every `.date()`, `.weekday()`
  and `.hour` of a stored instant in `core/`, `adapters/` and `ui/` goes through the two helpers.
  The `.date()` calls left are calendar wall times (a calendar drag's `new_start`, the DSL's
  `when`, a calendar item's `start_time`) and the coercions of a date field (`dto_helpers`, the
  mapper, `status_transitions._as_date`).
- **The natives a Python day-of read meets** (3a asked for them to be named): the reads see naive
  `L-str` stamps, plus the authored `…T00:00:00Z` `created_at` on user_admin's Goal, Habit and
  Principle (R6). `day_of` reads those as 17:00 the previous day in Vancouver; a re-ingest of their
  files heals them (the ingest door below). No Python day-of read meets an `L-nat` native.
- **In Cypher an instant is compared with a day's bounds, never sliced to its digits.**
  `stored_day_bounds(first_day, last_day, zone)` gives `[start, end)`, naive on the stored clock,
  compared as `datetime(x) >= datetime($start) AND datetime(x) < datetime($end)`; both sides read
  offset-less digits in the server's zone, so they agree. The sites: `find_by_date_range`, and
  `build_user_activity_query` / `build_due_soon_query` / `build_overdue_query`, on an instant
  field. The type rule decides which fields: `is_instant_field(entity_class, field)` (a `datetime`
  field on the model), which the backends pass. Also the streak-at-risk sort, choices needing a
  decision, the engaged-PathStep window and habit analytics' window. Before PR 4 the bounds are
  the host's digits, so every cohort compares as it did (an `L-nat` native by its digits, a
  true-UTC one by its UTC day); from PR 4 they are the zone's day. The MEGA-QUERY's events window
  reads `$window_start_day`, `day_of` of the window's start.
- **The one per-row day in Cypher** is the task creation rule's `created_at` day
  (`task_creation_due_date_cypher()`, shared by the vault door and the history backfill). A stamp
  with an offset (a native, or a `Z` / `±hh:mm` string, which covers every vault-door stamp) is
  read in `$zone` now. An offset-less one keeps its digits' day until `STORED_INSTANT_CLOCK` is UTC.
  Every caller passes `$zone`; the backfill script passes `SKUEL_TIMEZONE`. The ingest door's fix
  made this necessary: an authored evening `created_at` is now its true UTC instant, and its
  digits' day would be the next day.
- **The client doors.** Every request model's `datetime` field is `ClientDateTime`
  (`core/models/request_base.py`). An offset-less value is read on the current zone's clock
  (`from_wall_clock`) and held on the stored clock; an aware one is kept as it came.
  - The census: `ChoiceCreateRequest` / `ChoiceUpdateRequest.decision_deadline`,
    `ChoiceUpdateRequest.completed_at` and `EventUpdateRequest.completed_at` are live.
    `ChoiceDecisionRequest.decided_at`, `HabitCompletionFilterRequest.start_date` / `end_date`,
    `HabitSkipRequest.skipped_at` and `UserFilterSchema`'s four have no route reading them.
  - `tests/unit/models/test_client_datetime_fields.py` finds every Pydantic `datetime` field in
    `core/models`, and fails on one that is neither `ClientDateTime` nor a named response field.
  - The form generator unwraps `Annotated` (a `ClientDateTime` is still a `datetime-local`
    widget), and prefills a `datetime-local` with `to_wall_clock(value, current_zone())`, the
    inverse of `from_wall_clock`, so an unchanged re-save keeps its instant. A prefill is not a
    display: unlike `shown_in`, `to_wall_clock` reads an aware value as the instant it names,
    never as its own digits.
  - `validate_future_date` and `validate_past_date` compare a naive `datetime` with the zone's
    wall clock. No `datetime` field uses them today; one that does must compare the stored form
    (PR 5).
- **The ingest door** (`preparer._canonical_created_at`) reads an authored offset-less
  `created_at` in the current zone: the owner's under the sync's `zone_scope`, `SKUEL_TIMEZONE`
  for the content vault. A bare day becomes its first instant there. It still writes a `Z` string
  (R5). A re-ingest rewrites an authored-day `created_at` from `…T00:00:00Z` to the day's local
  midnight, so the R6 rows heal as their files sync.
  `status_transitions._as_datetime` now reads an offset-bearing value onto the stored clock, the
  clock `occurred_at` is on, where it had stripped it to UTC. The old UTC-naive reading was a
  seven-hour mix, hidden while the door read every naive value as UTC. PR 5 still collapses it
  onto `as_utc`.
- **Test craft:** `tests/integration/test_instant_days_in_zone.py` runs on a UTC process (the
  host's clock is not the zone's); each of its tests went red with `origin/main`'s file restored.
  Under `TZ=UTC`, 23 unit tests failed. 20 hand-build a naive stamp meaning the laptop's wall
  clock, and opt into `laptop_zone`. Three were rewritten: a test that compares with an instant's
  day uses `day_of`, never `.date()`, and "today's first instant" is
  `as_stored_clock(local_day_bounds(day, zone)[0])`, never a `datetime.combine`.
- **For PR 4:** flipping `STORED_INSTANT_CLOCK` to UTC also flips `_created_day_cypher` (the vault
  door's creation day), `stored_day_bounds` (every Cypher day window) and `from_wall_clock` (the
  client doors then store UTC). The golden files ran unchanged here.
- **Left as they were:**
  - Sorts over instants, for PRs 5–6: `entity_filters`' decision-deadline key, the Today page's
    `_choice_order`, and the builders' `ORDER BY n.{date_field}`.
  - The rolling windows (`now - N days`: life-path momentum, learning velocity, the embodiment
    cutoff). They are instant arithmetic on the stored clock, right in every era.
  - `ChoicesService` and `ChoicesLearningService` configure `date_field="decision_date"`, which
    names no `Choice` field; the facade delegates its range reads to core's `decision_deadline`.

### PR 4 — Cutover: pin, flip, migrate

Scope:

- **The pin:** `os.environ["TZ"] = "UTC"` + `time.tzset()` at each entry point before any clock read —
  `main.py`, the `./dev` targets, `scripts/`, `tests/conftest.py` (there is no shared import
  chokepoint: `core` is a namespace package). **Every graph driver factory asserts it:** a driver
  refuses to open unless the process is pinned. A test enumerates every `GraphDatabase.driver` /
  `AsyncGraphDatabase.driver` construction site (`services_bootstrap`, `neo4j_connection`,
  `unified_config`, scripts) and proves each goes through the check. The same hook holds the
  applied-record guard (§ Migration contract step 7), with integration tests on the testcontainer: a
  seeded graph whose record is missing or `reverted` is refused; a graph opened empty is stamped and
  opens again after a restart; a test fixture that clears the graph keeps or re-stamps the record.
- `STORED_INSTANT_CLOCK` flips to UTC.
- **The cooldown pin:** an integration test writes an activity report through the real writer in a
  process started under `TZ=America/Vancouver` and asserts `check_cooldown` counts it (red on the
  PR 3 code).
- The migration script (§ Migration contract), with unit tests for every rule, each stop case, a
  conflict (the transaction rolls back), typed compare-and-set on a native, a second `--confirm`
  (refused: non-zero exit, nothing written) and `--revert`; and an integration test against the
  testcontainer seeded with one row per rule.
- **(laptop)** After the migration: re-run the embedding staleness backstop. The vectors the
  hash-stamping backfill marked current within 7 h of an edit cannot be told apart; a one-time
  re-embed of the affected labels is the only certain remedy (OpenAI calls — Mike's OK, or leave it).

**Deploy:** § Migration contract step 7 — merged in the sitting, before 2026-11-01 and before the
laptop's zone changes (R4). PR 4's row session — a local session, from PR 3 on — prepares the PR
and stops without merging it (§ PR 4 hand-off and the sitting); PR 5 does not start until Mike says
the sitting is done.

**Acceptance (the row session):** the tests above pass — the guard's refusals and the empty-graph stamp among
them — and CI and the Codex gate are green on the unmerged PR, titled `[awaiting sitting]`.
**(laptop — the sitting, on AuraDB):** `--verify` finds every manifest row at its new value, the
applied record in state `applied`, and the classification check holding; a fresh census is refused;
generating an activity report twice within the hour — the second is refused by the cooldown; a share
made now reads "just now" and its notification shows the wall-clock time; the GradeBook exchange
order and the review badges are unchanged for the live exchanges (snapshot before and after); the
embedding check has run; the ledger PR records PR 4 as merged and deployed.

**Left by PR 4 for the sitting and the rows after it:**

- **The pin** is `pin_process_clock_to_utc()` (`core/utils/process_clock.py`), the first
  statement of `main.py`, `tests/conftest.py`, every script that opens the graph, and the two
  notebooks (since deleted, #1444); `./dev` exports `TZ=UTC`. Every driver is built by `open_async_driver`
  (`adapters/persistence/neo4j/graph_driver.py`), which refuses an unpinned process.
  `tests/unit/test_graph_driver_construction_sites.py` holds both: no other file names a driver
  constructor, and every graph-opening entry point pins before its first first-party import.
  Four dead connection-smoke scripts that opened AuraDB with raw drivers, referenced by nothing,
  were deleted: three in `scripts/` (test_neo4j_connection, test_sync_vs_async, test_async_neo4j)
  and test_simple_chunk_verify in `tests/unit/`.
- **The guard.** `Neo4jConnection.connect()` is async and opens a graph in three steps: the driver
  (the pin), the waking probe (`connect_with_retry`, which `Neo4jAdapter.connect` used to run
  itself), and `require_utc_instants` — a graph holding data is refused unless its
  `(:MigrationRecord {name: 'utc_instants_2026_10'})` is `applied`, and an empty one is stamped —
  after the record's name is made unique (`MigrationRecord_name_unique`), so separate processes
  opening one empty graph at once write one record; `--confirm` ensures the constraint too. The
  record's states are `MigrationState` (`core/models/enums/migration_enums.py`); a state it does
  not name is refused, never read as "no record". The script's manifest is typed end to end
  (`Manifest`, `ManifestRow`, `NodeKey` / `RelKey`, `Pair`).
  `get_connection()` is async too. The migration script opens with `utc_instants_guard=False`.
  `clean_neo4j`, `test_yaml_roundtrip`'s clear and `scripts/clear_neo4j.py` keep the record.
  PR 9 keeps the guard and removes the pin (R8). (Since the uid grammar arc's close the guard is
  `require_migration_records` over `DATA_MIGRATIONS` — this record and `uid_grammar_2026_10` —
  and the migration script opens with `Neo4jConnection(requires=())`.)
- **The flip.** `STORED_INSTANT_CLOCK` is `UTC`. The helpers keep their `None` branches, which
  PR 9 deletes with the constant; `tests/unit/utils/test_timestamp_helpers.py` pins them with
  `stored_clock_host`.
- **Test craft.** `laptop_zone` no longer forces the host zone: it is a pinned process with the
  default zone America/Vancouver. A stamp written at a laptop wall time is
  `laptop_wall(y, m, d, …)` (`tests/helpers/laptop_clock.py`), its UTC digits. A test of the
  pre-cutover code — the migration's corpus — patches `STORED_INSTANT_CLOCK` to `None` and forces
  the old zone (`tests/integration/migrations/test_utc_instants_migration.py`). A test that
  empties or reads the whole graph takes `scratch_neo4j_container`. The golden files were
  regenerated under the pin: the Shared page's two relative times read "7h ago" (their age), not
  "14h ago"; every other surface renders as before.
- **The cooldown pin** is `tests/integration/test_cooldown_under_the_pin.py`: a probe process
  (`tests/integration/probes/cooldown_under_the_pin.py`) started under `TZ=America/Vancouver`
  pins itself, writes a generated report and asks `check_cooldown`. On the PR 3 code (a worktree
  of `main` `3ecd663f4`, the probe without its pin) the stamp landed seven hours behind and the
  count was 0.
- **The census, read-only against AuraDB from this branch (2026-09-28 14:52Z; the same at 16:50Z
  after the review rounds):** 6,863 values;
  1,236 to shift, 5,625 to leave; 31 pairs for the classification check. Two stops, each a
  millisecond native where a millisecond native is not its writers' shape:
  `EntryReport.updated_at` on `er_e7ca22a9` (`2026-08-01T17:10:51.959Z` — the census attributes
  it to `retitle_entry_reports.py`'s `datetime()`), and `MEMBER_OF.joined_at` from `user_uxsmoke`
  to `group_default_user_admin` (`2026-09-25T23:06:45.126Z` — the PR 6a live-case script's, per
  the census; no paired stamp settles it). Mike ruled both left, true UTC (2026-09-28); they are
  `RULINGS` in the script, keyed to their exact values, and with them the census completes:
  1,236 to shift, 5,627 to leave, no stops.
- **For the sitting:** run the census from the PR 4 branch (the manifest lands in
  `~/.local/state/skuel/utc_instants_2026_10/`), then merge and pull, then
  `--confirm <hash>` with the census's hash, then `--verify`. The app refuses to start between the
  merge and `--confirm` (the guard) — expected. The census takes a few seconds.
- **Found, not fixed:** the two notebooks query `:KnowledgeUnit`, a label the graph no longer has,
  and the editor notebook imports from a stale path; only their driver lines were changed.
  Both deleted in #1444.
- **The sitting (2026-09-28)** ran as § Migration contract step 7 lays out; the ledger row holds
  its results. It surfaced a defect outside the arc: a generated activity report failed at save,
  because `ProgressReportGenerator` stored `detect_cross_domain_patterns`' `Result` in the report's
  metadata rather than its value — fixed in #1442 before the cooldown check. The same generation
  logs `Failed to collect knowledge intelligence: 'GraphContext' object has no attribute 'nodes'`
  (the optional-intelligence safety net catches it; fixed after the sitting in #1444, which found
  the same readers also listed other users' tasks as knowledge). The embedding check was the certain
  fix: the hash on the 30 stale entities was cleared, so `--stale` re-embedded every one.
- **For PR 5:** the corpus is UTC and every process is pinned; a naive `datetime.now()` is UTC.
  The manifest the sitting applied is `~/.local/state/skuel/utc_instants_2026_10/manifest-e095aab7….json`,
  kept as the record. `--revert` no longer applies: the app has written since, so any fix goes
  forward (§ Migration contract, step 6).

### PR 5 — Readers compare aware values (`core/`)

Scope: every Python comparison, subtraction, sort, `min`/`max` over instants in `core/` — model
methods such as `Entity.is_recent`, services, event handlers, report periods, curriculum substance —
compares `as_utc()` values against `now_utc()`, tolerant of naive and aware values alike. That
includes the naive sentinels a sort falls back to (`datetime.max` in `get_decision_deadline`) and the
pairing in `status_transitions` of a UTC-naive `created_at` with a local-naive completion moment.
The disagreeing normalizers (`parse_iso_utc`, `as_naive_utc`, `_naive_local`,
`_parse_progress_date`, `_model_clock`, `status_transitions._as_datetime`) collapse onto `as_utc`.
Behaviour-neutral under the pin; it removes the remaining latent `TypeError`s.

**Acceptance:** no comparison site in `core/` reads a naive `datetime.now()` (the remaining `DTZ005`
hits are writers, PRs 7–8); unit tests put naive and aware values — and a missing value — in one
list, sort and window; forced `TZ=America/Vancouver` unit tests on the touched domains pass.

**Left by PR 5 for the rows after it:**

- **The readers' helpers** are in `timestamp_helpers`. `instant_of(value, zone)` reads a stored
  stamp of any shape — an offset-less or offset string, a Neo4j native, a `datetime` — as aware
  UTC; a bare day is its first instant in `zone`; an absent or unreadable one is `None`.
  `instant_key(value, missing=EARLIEST_INSTANT)` is the sort key (`LATEST_INSTANT` puts an absent
  one last), and `span_days(instants)` the whole days from the earliest to the latest, in any
  order. A reader compares `as_utc` / `instant_of` values with `now_utc()`.
- **The normalizers collapsed onto `as_utc`.** `parse_iso_utc` and `report_periods.as_naive_utc`
  are deleted; their callers read through `instant_of`, the two in `ui/` (the exchange thread's
  sort, the report page's cutoff) included. `curriculum._naive_local` and the populator's
  `_parse_neo4j_datetime` (which stripped an offset without converting it) are deleted.
  `_spawn_orchestrator._model_clock` is `as_stored_clock`. `status_transitions._as_datetime` is
  `instant_of` then `as_stored_clock`: `occurred_at` stayed naive until PR 7, which made it aware
  and reads the row's stamp through `instant_of` alone. The goal-progress door's
  `_parse_progress_date` reads a client value through `from_wall_clock`, in the current zone. It is
  a client door that 3b's census missed because the field is a `str`, and it has no route.
- **Report periods.** `ReportPeriod`'s comparisons read both sides through `as_utc`;
  `data_cutoff(now)` returns the earlier of the two as it came. The report services compare with
  `now_utc()`. Their naive `now` stays only where it becomes a stored bound (the trailing window's
  anchor, `data_cutoff`, `review_date`): a writer, for PR 8. `PeriodEligibility` runs on aware UTC.
- **Sorts over instants compare instants, never strings**: the shared keys (`get_created_at_attr`,
  `get_decision_deadline`, `get_updated_timestamp`, `make_attribute_sort_key`), the Activity lists'
  created, updated and deadline keys (`core/utils/activity_list_views.py`), the search router's cross-domain sweep. The dead
  `get_completed_at` and `get_due_date` are deleted.
- **`validate_future_date` / `validate_past_date`** compare a `datetime` as the instant it names.
  A `ClientDateTime` value is on the stored clock by the time a field validator runs, so
  `_now_like`'s "a naive value is a wall clock" read it seven hours off; it is deleted. No
  `datetime` field uses them yet.
- **Defects this PR fixed.** Each test was red on `origin/main`:
  - `score_choice` subtracted a `date` from `decision_deadline`, raising on every choice with a
    deadline. The search router swallowed the error, so those choices were never scored. It now
    scores the deadline's day in the zone.
  - A task's `completion_date` is a bare day string, and `PeriodEligibility` read it as UTC
    midnight. Since PR 4, a Vancouver week starts at 07:00Z. So a task completed on a period's
    first day fell outside that period, and one completed on the next period's first day fell
    inside it.
  - `RelativeOffset.resolve_to_date` took the day of the anchor's digits. Since PR 4, a Vancouver
    evening engagement dated its spawned instances a day late. It is now
    `resolve_to_date(anchor, zone)`, in the engaging user's zone.
  - The knowledge-pattern analyzer failed on any user with both vault-ingested (`…Z`) and
    UI-created (naive) entities, through its sort, spans and `min`/`max`. The same mixed shapes
    broke:
    - the default choices deadline sort (a naive `datetime.max` sentinel);
    - the context's MOC sort (a string beside a native);
    - `Entity.is_recent`, live in `entity_to_response`;
    - the learning-loop turnaround and mastery velocity (a swallowed `TypeError`).
- **Left in `core/` (193 `DTZ005`, from 212).** None is a comparison.
  - Writers, for PRs 7–8.
  - In-process timers, for PR 8:
    - the search router's and ingestion's durations;
    - the embedding worker's uptime;
    - the system health latency;
    - `UserContext.is_cached_valid`;
    - the schema-change history.
  - Parse-boundary fallbacks to a naive now, for PR 7: `ps_adaptive_service`'s masteries,
    `notification_service._coerce_created_at`, `PersistedInsight.from_dict`, `completion_dto`
    (deleted 2026-12-17 with the non-entity DTOs), `edge_metadata`.
  - Hand-built Cypher parameters, for PR 8:
    - the embodiment cutoff;
    - `cross_domain_analytics_service`'s `start_date`;
    - life-path momentum;
    - the rich context window (`user_context_builder`'s `resolve_report_period(window,
      datetime.now(), …)`).
  - `get_behavioral_insights` (PLANNED) is left, as ruled.
  - `validation_helpers.validate_date_range`'s `datetime` branch reads the digits' day and has no
    production caller.
- **For PR 6.** `get_updated_timestamp` returns an instant; its caller in
  `adapters/persistence/neo4j/user_context_queries.py` needs no change. `ui/learning_loop/report.py` and
  `activity_reports_ui` still pass a naive `datetime.now()` to `resolve_report_period` and the
  period's comparisons. These are tolerant now but read the process clock: swap them to
  `now_utc()` where the period is only compared, as `find_by_period` does.
- **Test craft.**
  - `tests/unit/test_instant_readers.py` puts naive, aware and absent values in one list. Its
    `vancouver_process` fixture forces the process clock with `forced_zone`, which proves a reader
    does not read the process clock. `vancouver_user` sets `current_zone_var`.
  - A whole-suite probe: a pytest plugin (`-p`, on `PYTHONPATH`) with a session-scoped autouse
    fixture. It sets `TZ=America/Vancouver` and calls `time.tzset()` after the conftest pin, then
    restores both.
    - On `main` it failed 6 tests. 3 are the pin's own tests, which fail by design. The other 3
      depend on the process zone: `_model_clock`, and two tests that build their stamps with a
      naive `datetime.now()`.
    - Here it fails 5: the 3 pin tests, and the 2 that build their stamps with a naive
      `datetime.now()` — a writer's clock, PR 8's (`test_timestamp_helpers`'
      `test_naive_and_aware_stamps_of_one_moment_subtract_to_zero`,
      `test_persisted_insight_stamps`' `test_a_naive_and_an_aware_stamp_of_one_moment_score_alike`).
      The new tests pass under it.
  - The integration suite under `-n 2 --dist loadfile` fails `test_picker_search_owner_scoped`
    and `test_task_completion_doors_three_click` by ordering. Both pass serially, here as on
    `main`.

### PR 6 — Readers compare aware values (`adapters/`, `ui/`, `scripts/`)

Scope and acceptance as PR 5, for the Python side of `adapters/`, `ui/` and `scripts/`.

**Split by language (6a's census, 2026-09-28).** The Python side is small, about a dozen
sites. The census also found about 50 Cypher `ORDER BY` and comparison sites in
`adapters/persistence/` that order or compare an instant property raw. Several sit on
columns that mix strings and natives, where Neo4j orders by type before value, so a
string row sorts first under `DESC` whatever its age (Pattern 10). § Architecture #2 and R5
require every Cypher ordering or comparison of a stamp to coerce with `datetime()`, and no
other row owns these sites. So the row splits into two sub-rows, each on its own branch
(`claude/utc-arc-pr-6a`, `claude/utc-arc-pr-6b`):

- **6a — the Python side.** Every Python comparison, sort and day-of read over instants in
  `adapters/`, `ui/` and `scripts/`.
- **6b — the Cypher side.** Every Cypher `ORDER BY`, comparison, `min` / `max` over an
  instant property in `adapters/persistence/` coerces with `datetime(...)`: the list below,
  re-verified. The dynamic builders (`ORDER BY n.{field}`) coerce when the field is an
  instant (`is_instant_field(entity_class, field)`, 3b's type rule). A calendar field keeps
  its raw order. Acceptance: an integration test per live site seeds both shapes through
  the real writers and reads the order back (the craft of `TestNewestFirstCoercion` in
  `test_created_at_window_coercion.py`); the grep that finds no raw ordering of an instant.

**Left by PR 6a for the rows after it:**

- **Helpers.** `day_named(value, zone)` is the calendar day a stored value names: a day
  is itself, a moment is its day in `zone` (`day_of`), and an absent or unreadable value is
  `None`. `_search_mixin._range_day` and the docs tools read through it.
- **What moved.**
  - The period prompt (`activity_reports_ui`) reads one `now_utc()`;
    `ui/learning_loop/report.py` the same.
  - The Today page's choices order by the deadline's instant (`instant_of`, absent last),
    and `moment_is_on_day` reads every stored shape.
  - The context's recently viewed KUs sort by instant.
  - `_range_day` takes a moment's day in the zone.
  - The two graph scripts' "oldest wins" (`cleanup_duplicate_vault_tasks`,
    `audit_graph_hygiene`) read `created_at` as an instant. A group with an absent or
    unreadable stamp has no provable oldest: it goes to review, never to deletion.
  - `docs_freshness` and `docs_review_scheduler` hold mtimes aware and count days since a
    review as calendar days in `SKUEL_TIMEZONE`.
- **Deleted, no caller:**
  - `form_helpers.parse_datetime_safe`: a date-only string became a midnight instant. The
    docs and skills now say a client datetime is `ClientDateTime`.
  - The `docs_discovery` script in `scripts/`: it raised on every unquoted YAML date.
- **Defects fixed.** Each test was red with `origin/main`'s file restored:
  - The period prompt read the process clock. Under the pin that is UTC, so this was
    latent; off it, a week that closed at 07:00Z read "still open" until 07:00 on the
    naive clock.
  - The Today page sorted a `-07:00` deadline by its digits. No stored `Choice` has a
    deadline yet, so this was latent.
  - A naive and an aware `last_viewed_at` raised in the context's sort. Every stored row is
    native, so this was latent.
  - `_range_day` took a moment's digits' day. It has no datetime caller, so this was latent.
  - A whole-second `…Z` stamp sorted after a fractional one from the same second in both
    scripts.
  - An absent `created_at` sorted first in `cleanup_duplicate_vault_tasks` and made its
    task the keeper, so a readable twin could be proposed for deletion. In
    `audit_graph_hygiene` an unreadable stamp sorted last, yet its task may be the oldest.
  - An offset-bearing `last_reviewed` raised in `docs_freshness` and read as never reviewed
    in the scheduler.
- **Left, as assigned:**
  - `DTZ005` in `ui/` reads 0.
  - The 19 in `adapters/` are writers (PR 8), `schema_service`'s cache timer (PR 8), and the
    two hand-built Cypher bounds PR 5 gave PR 8 (`build_simple_prerequisite_chain`'s
    `as_of_date`, `build_rich_context_params`' window end).
  - The parse boundaries (`neo4j_mapper`, `_backend_helpers.to_native_datetime`) are PR 7's.
  - In `scripts/`, the hits left are writers (seed data, `generated_at`, `exported_at`,
    `add_frontmatter`'s `updated:` day from a local mtime), display and probe values.
- **For 6b — the census (read-only, `main` `1ecf37b1c`; line numbers are hints).**
  - **Shapes on AuraDB (2026-09-28):**
    - `updated_at` mixes strings and natives on Task (75 / 2), Goal (2 / 1), Habit (3 / 3),
      Ku (1 / 121) and UserEntry (77 / 2).
    - `created_at` is all strings on Task (77), Ku (122) and UserEntry (79).
    - EntryReport, RevisedExercise and Group `created_at`, and PathStep and LearningPath
      `updated_at`, hold only natives today, but their writers write both shapes.
  - **Live, on a mixed column:**
    - `_user_entity_mixin.get_user_entities`' `ORDER BY e.{sort_by}`, where
      `list_recent_for_user` passes `updated_at`: the entity picker's recent list.
    - `_search_raw_mixin.faceted_search_raw`'s `ORDER BY entity.{sort_field}`
      (`UPDATED_DESC`; Ku/PS/LP relevance falls back to `search_order_by`, `updated_at`).
    - `crud_queries`' `build_text_search_query`, `build_graph_aware_search_query`,
      `build_array_contains_query` and `build_array_any_match_query`
      (`ORDER BY n.{order_by}` from `search_order_by`).
    - `_user_entry_content_mixin.get_vault_notes_for_context`'s
      `ORDER BY coalesce(e.updated_at, e.created_at)`.
    - `exercise_backends._exercise_status_tail`'s `ORDER BY living.updated_at` (the latest
      living entry).
  - **Live by writers, one shape today:**
    - EntryReport `created_at`: `learning_loop_fragments`' `ORDER BY
      latest_report.created_at`, and its raw comparison `prior_report.created_at <
      datetime(self_created_at)`, where a string left side is null. Also
      `_user_entry_report_query_mixin.get_student_exchange_summaries_raw`, and
      `exercise_backends`' `list_for_submission`, `get_reports_for_student_exercise` and
      `get_reports_by_teacher`.
    - RevisedExercise `created_at`: `exercise_backends`' `list_for_student` and
      `get_for_teacher`.
    - Group `created_at`: `collab_backends`' `get_user_groups` and
      `get_teacher_groups_with_stats`.
    - PathStep / LP `updated_at` and `created_at`: `_lp_progress_mixin`,
      `curriculum_backends`' PS reads, and `_knowledge_context_mixin`'s LP read.
    - `sharing_backend.query_shared_with_me`'s `max(at)`: `exercise_backends` writes a
      string `SHARES_WITH.shared_at`, the sharing writer a native.
  - **One shape, raw** (right to the second; coerced for R5):
    - UserEntry `created_at` across the `_user_entry_*` mixins, `exercise_backends`,
      `cross_domain_backend` and `user_context_queries`' `max(sub.created_at)`.
    - Activity, Ku, Exercise, FormTemplate, User `created_at` across `activity_backends`,
      `domain_queries`' `build_user_activity_query` /
      `build_active_query`, `exercise_backends`, `forms_backends`,
      `template_attachment_backend`, `_hierarchy_mixin`, `_knowledge_context_mixin`.
    - The CRUD list's `ORDER BY n.{field}` (`unified_query_builder`, `crud_queries`' sort
      builder; the list default is `created_at`).
    - Choice `decision_deadline` (`get_pending_choices`, `get_choices_needing_decision`).
    - `build_due_soon_query` / `build_overdue_query`'s `ORDER BY n.{date_field}`, which
      already take `instant_field`; their instant callers have no route.
    - ActivityReport `period_end`.
    - `user_backend.get_active_learners`' `last_active_at` (no caller).
  - **A day beside an instant:** `cross_domain_backend.get_recent_activities` orders
    `toString(completion_date)` and `toString(achieved_date)` (days) with
    `toString(mastered_at)` (an instant). Compare instants: a day as its first instant in
    `$zone`.
  - **Dead:** `_semantic_similarity_queries.build_related_topics_timeline_query` compares a
    string `valid_from` with `datetime()` raw. Nothing calls `SemanticSimilarityQueries`
    (the module was deleted after the arc, in the G13 dead-builders PR, #1524).
  - **Checked and fine:** native-only columns compared raw (Insight, Session, AuthEvent,
    SearchEvent, VIEWED, IN_PROGRESS, MEMBER_OF, MASTERED, Notification…), and
    `embedding_updated_at < datetime(n.updated_at)` (the embedding backstop).
- **Found, not fixed (outside the arc):**
  - `scripts/validate_cross_references.py`'s `get_doc_last_modified` asks git for
    `--format=%Y-%m-%d`, which is no git format: it prints `%Y->-`, so the stale-skill check
    never fires. It needs its own PR, because a working check may start warning. Fixed in
    #1451: the check reads the UTC day of `%cI`; fixed, it flagged 29 of 30 skills.
  - The rest of `form_helpers`' parse family (`parse_date_safe`, `parse_time_safe`,
    `parse_enum_safe`, `parse_activity_filters`) has no production caller, and
    `ERROR_HANDLING.md` still says the six activity `*_ui.py` files use them. Deleted in
    #1467, with the docs that named them.
- **Test craft.**
  - A test of a period boundary freezes the clock with `time_machine.travel(<float>,
    tick=False)` inside `forced_zone("America/Vancouver")`. That puts the naive clock seven
    hours behind UTC, which is what a naive `now()` reads off the pin.
  - A script's rule is tested by importing it from `scripts/` on `sys.path`, as
    `test_cleanup_duplicate_vault_tasks.py` does.
  - The unit suite passes pinned. Under the forced-Vancouver probe (§ PR 5 test craft) it
    fails the same 5 tests as `main`, and the touched files pass under
    `SKUEL_TIMEZONE=Asia/Bangkok`.
  - A staged deletion must be in the index before the unit suite runs:
    `test_secret_scan_floor` and `test_graph_driver_construction_sites` read `git ls-files`
    and fail on a file deleted from the tree alone.
  - **CI's unit tier went red at 00:16Z** on `test_activity_report_service`'s "today",
    which read the host's day. Since PR 5 a bare completion day is the user's day. So from
    00:00Z to 07:00Z the host's day is tomorrow in Vancouver, and it fell outside the
    period. The test and its month-boundary siblings (the "current month" in
    `test_activity_report_service` and `test_progress_report_generator`) now read
    `today_in(...)`.
  - The probes that found them run the whole unit suite on a moved clock: a `-p` plugin
    whose session fixture holds `time_machine.travel(<timestamp>, tick=True)`, set to
    03:00Z today and to 03:00Z on the 1st of a month. `faketime` is not installed on the
    laptop.
  - A jump of days also fails tests whose module-level constants read the clock at import,
    such as the Today orchestrator's `TODAY`. Tell those apart by running the same jump to
    a day that crosses no boundary.

**Left by PR 6b for the rows after it:**

- **The rule, in one place.** `comparable_property(alias, field, model)`
  (`adapters/persistence/neo4j/query/cypher/_helpers.py`) is how a query orders and compares a
  property: an instant field (`is_instant_field`) is read through `datetime()`, any other field
  as stored.
  - Every dynamic sort key goes through it: the four `crud_queries` search builders, the CRUD
    list, the unified builder's filter branch, `get_user_entities`, `faceted_search_raw`,
    and `find_connected_activities`. `Entity` answers the type rule there: its sort keys are
    Entity's stamps, calendar values or a number.
  - The due-soon and overdue builders order by `datetime(n.{date_field})` when `instant_field`.
  - **`build_search_query`'s range operators compare an instant field as instants on both
    sides.** So `find_by(completed_at__gte=…)` now returns both storage shapes.
    `test_habit_completion_temporal_split` pinned the old trap and now pins this. Pattern 10b
    and Key Rule 18b are rewritten.
- **Every static ordering and `min` / `max` of an instant reads it through `datetime()`,**
  native-only columns included (a no-op there).
  - A `toString` order of instants is now an instant order: the Shared lists, the search
    gaps' tie-break, the exchange thread and the exchange summaries.
  - `get_recent_activities` orders by one instant, with a completion day as its first instant
    in `$zone`.
- **Comparisons are coerced where any writer stores a string:** the supersede rule
  (`SUPERSEDED_COPY`, UserEntry `created_at`), the `find_by` ranges, and the dead
  semantic-similarity validity window. A comparison of a column that every writer stores as
  a native stays raw, which is what 6a's census ruled. These are:
  - sessions, reset tokens and the rate-limit windows;
  - the retention prunes (the SearchEvent window is the one indexed temporal);
  - device pairing, and the embedding backstop's left side;
  - the vault sweep's `vault_line_retired_at`;
  - the analytics running maxima;
  - `READY_TO_REVIEW` and the default-audience `joined_at`;
  - the review standing's `prior_report.created_at`, and `_ENGAGED_AT`'s type-filtered max.
- **Defects fixed.** Each test in `tests/integration/test_instant_ordering_mixed_shapes.py`
  went red with only its file restored from `origin/main`.
  - Mixed columns, where a string-stamped row came first under `DESC` whatever its age:
    - the teacher's groups (`Group.created_at`: the service's create is a string, the
      default group a native);
    - the picker's recent list (`Task.updated_at`: an edit is a string, a vault re-sync a
      native);
    - the Ku text, tag and faceted searches (`Ku.updated_at`);
    - a student's revisions (`RevisedExercise.created_at`: the service's create is a string,
      the combined report-and-revision write a native).
  - Pending choices sorted their deadline strings by digits. A client deadline keeps its
    offset, so a `-07:00` 10:00 deadline listed before a 12:00Z one.
  - The Shared lists and the search gaps ordered the `toString` of natives, which ranks a
    whole second after its own fractions. `max()` of a string and a native is the string
    (probed).
- **The instrument.** `tests/unit/test_cypher_instant_ordering.py` reads every string literal
  in `adapters/persistence/`: it walks the AST, rebuilds f-strings and skips docstrings. It
  fails on:
  - a raw read of an instant property in an `ORDER BY` or a `min(` / `max(`;
  - a dynamic `alias.{…}` read outside its reviewed allowlist.

  It found 90 such reads on `origin/main`. Instant names are `*_at` plus `MODEL_INSTANTS`,
  each pinned by `is_instant_field`, plus two edge stamps. It does not see aliases,
  comparisons, or order keys composed outside an `ORDER BY` literal (`domain_queries`'
  `order_clause`, `_exercise_status_tail`'s `order_by` literals). Those were censused by
  hand.
- **Left as they are:**
  - `list_steps_raw`'s `order_field` is an expression composed in core (`s.{order_by}`),
    under the field-name ruling (`field-name-guarding-in-cypher.md`). Only `s.sequence`
    reaches it. A caller that passed an instant field would order raw.
  - `batch_cypher_builder`'s `_FILTER_OP_MAP` had no caller (since deleted with its
    builders in the G13 batch-builders PR), and a relationship property has no model for
    the type rule. (`intelligence_queries`' relationship-property filter,
    censused beside it, was deleted with its module on the batch-6 ruling.)
  - The two `UserEntry.updated_at` readers (`_exercise_status_tail`'s living entry and
    `get_vault_notes_for_context`) are coerced, but have no mixed-shape test. The column's
    natives come from the report and approval writers, and the census did not show one
    reaching a living entry or a knowledge note.
  - Two dead query modules were coerced here, not deleted: `SemanticSimilarityQueries` and
    `_progressive_learning_queries`. Neither was in the PLANNED tier; both were deleted after
    the arc in the G13 dead-builders PR (#1524). (`intelligence_queries`, the third in this census,
    was deleted on the batch-6 ruling.)
  - A correction to 6a's census: `EntryReport.created_at` is native-only by writer (both
    writers are `datetime($now)`).
- **Oldest or newest deciding a write, in Cypher (6a's round-2 sibling rule).** No Cypher
  ordering decides a deletion. In Cypher an unreadable stamp cannot win: `datetime()` raises,
  and the statement fails with nothing written. An absent stamp sorts last under `ASC` and
  first under `DESC`. The orderings that decide a write:
  - the extraction twins' merge target (`get_user_active_extraction_twins`, oldest first,
    so an absent stamp never wins). It agrees with the F4 fixer's instant order.
  - the default group's owner (`get_admin_uid`, oldest first).
  - the vault door's file-or-skip (`get_latest_copy_of_note`, newest first). An absent
    stamp would win here, but every writer of a copy stamps `created_at`.
- **Found, not fixed (outside the arc):** `TranscriptionService.list` passes `user_uid=`
  and `status=` to `backend.list`, which takes `filters=`. `GET /api/transcriptions` always
  passes `user_uid`, so the route raises `TypeError`.
- **Test craft.**
  - A mixed-shape test places the Python writer's stamp a day either side of a native that a
    Cypher `datetime()` writer stamps with the database's clock (`time_machine.travel` of a
    timestamp). A writer that takes `$now` is given the instant directly.
  - Every test reads the stored `valueType` back.
  - For a same-shape column whose raw order is still wrong, seed the order that fails: two
    shares half a second apart on a whole second, or offsets whose digits disagree with
    their instants.

### PR 7 — Writers stamp aware UTC: models and the parse boundary

Scope: the entity and model default factories (`default_factory=datetime.now`: 33, in 23 files, on
2027-01-01; 47 when the arc was ruled, 7 of them on DTOs, which are gone — ADR-092) use
`now_utc`; the parse boundary (`from_neo4j_node`, `convert_neo4j_datetime`,
`to_native_datetime`) returns aware UTC for every `datetime` field; the mapper writes an aware stamp
as a `+00:00` string (R5: still a string).

**The unit of change is a field (2027-01-01).** Once a field's stamp is aware, a naive
`datetime.now() - field` raises `TypeError`, and the line between this row's default factories and
PR 8's services and timers cuts through such pairs. `UserContext.last_refresh` is one: this row's
default factory, stamped again by `user_context_cache.py`, and subtracted from a naive now in
`UserContext.is_cached_valid`, which "Left by PR 5" lists as a PR 8 timer. So a field's factory, its
other writers and every value it is compared with or subtracted from move in one PR. Where two rows
name a field, the row that takes it says so here. This row took `BaseEvent.occurred_at` (a default
factory that § PR 8 named too), `UserContext.last_refresh` and the schema-change history's stamps.

**The row opens with a census of what landed since PR 6b** (`62d4049b5`, 2026-09-28): raw Cypher
orderings and comparisons of an instant, and Python readers that compare a stamp without `as_utc` or
`instant_of`. From this row on, one column holds stamps with an offset beside stamps without one: a
raw Cypher ordering sorts them as text, and a Python ordering of the two raises.

**Done ahead of the row (2026-12-22, #1902): the one request parse boundary registered here**
(by #1488's Codex round 3). `_CompletionMixin.track_habit` reads its request's `completion_date`,
a string: a day with no time is that day's first instant in the user's zone (its midnight on
the user's wall clock, `from_wall_clock`), and a string with a time is the instant it names, as
written. The
rule is in the method's docstring (`core/services/habits/_completion_mixin.py`). The method had
read every string with `datetime.fromisoformat`, so a bare `"YYYY-MM-DD"` — the shape the
calendar's door hands it, and one `TrackHabitRequest`'s `date` may carry — became naive
midnight, read as UTC: west of UTC the previous local day, for the
completion's day and for what that day feeds (the streak, `last_completed` as `habit_overdue`
reads it, the derived adherence's weekday / weekend, window and creation-day cuts). The doors:
`POST /api/habits/track`, which has no UI caller, and the calendar's per-day complete door
(`POST /cal/habit/{uid}/complete`, "Mark Complete" in the item-details modal the calendar and the
Today page open), through `CalendarService.record_habit_occurrence`. The method's `date` branch
had no caller (the request model types the field `str`, and refuses a `date`), and is gone.

Measured through `record_habit_occurrence` on the integration graph, the process on UTC, the day
completed at a local time whose UTC day is another day where the zone has one:

| Zone | Before | After |
|---|---|---|
| `America/Vancouver` | stored at the day's UTC midnight; the calendar reads the day pending; a second call fails | stored at the day's first instant there; the day reads done, the days beside it pending; a second call answers the first completion and writes nothing |
| `UTC` | the day reads done; a second call answers the first | the same, the same stamp |
| `Asia/Tokyo` | stored at the day's UTC midnight, 09:00 there; the day reads done; a second call answers the first | stored at the day's first instant there; the same reads |

Over HTTP for a Vancouver learner, late on a day UTC has already left: the daily plan
(`GET /api/context/next-action`) and the Insights "right now" card name the habit, and neither
names it once the day is completed at the calendar's door. A day completed at the door after an
evening kept as it happened extends the streak to two; a weekends habit completed for a Saturday
and a weekdays habit completed for a Monday each count one kept day (both read none before). At
`POST /api/habits/track` a string with a time is stored as it was sent, with or without an
offset, before and after. The tests: `tests/unit/services/habits/test_track_habit_completion_date.py`,
`tests/integration/test_habit_completion_bare_day_in_user_zone.py`. The live graph, read-only on
2026-12-22, held one completion, at its day's first instant in its owner's zone: no stored stamp
is on the wrong day.

**Acceptance:** no `default_factory=datetime.now` remains; a model written and read back carries
aware UTC stamps; an integration test reads a mixed column (offset-less UTC string, `+00:00` string,
native) back all aware and sorts it with a missing value; a habit's completion day reads the same
before and after.

#### Left by PR 7

- **What moved.** The 33 factories are `now_utc`, and so are the 40 other writers that hand one of
  their fields a Python value (`completion_moment`'s fallback, the backend's `updated_at` patch stamp
  on `update` and on the guarded write, the ingestion preparer's `updated_at`, the notification and
  insight writers, among them). Three values that were put on the stored clock on purpose are the
  aware instant itself: `completion_moment`'s widened day, the ingest door's completion moment and the
  PathStep engagement's spawn anchor (`created_at`, `updated_at` and a spawned choice's
  `decision_deadline`).
- **The parse boundary.** `neo4j_mapper`'s `datetime` branch, `convert_neo4j_datetime` and
  `to_native_datetime` answer aware UTC for an offset-less string, an offset string, a native and a
  Python value. The readers that go round them do too: the PathStep engagement gateway and mastery
  service, the ingestion tracker and history, the LifePath designation, insights, notifications,
  chunked content, transcriptions, invoices, edge metadata, and the context's activity-report stamp.
  A read needs `as_utc` only where a raw value can still arrive.
- **The storage shapes are as they were (R5).** A string stamp is a string that ends in `+00:00`; a
  native one is a native. Older rows and the writers of rows 8a and 8b keep offset-less strings beside
  them, so a column is mixed, and a text ordering of one is wrong (`…10:00:00.5` sorts after
  `…10:00:00+00:00`). No raw Cypher ordering of an instant was found.
- **Two answers changed, each with a test that fails on the parent commit.**
  - A step mastered through `record_knowledge_mastery` stores a native `last_practiced`, which
    `PsAdaptiveService._query_user_masteries` handed to `fromisoformat`: the whole read answered
    nothing. So the SEL journey counted no mastered step, and the personalised curriculum offered the
    learner steps already mastered. Both now read every mastery
    (`tests/integration/test_sel_journey_counts_mastered_steps.py`).
  - A stamp within its offset of the calendar's edge (`9999-12-31T23:59:59-08:00`) names no moment in
    UTC. The mapper refuses it as it refuses any value it cannot read, on a read and on a write, and
    the vault door refuses the one file, naming the field. A day beside the edge (`completed_at:
    9999-12-31`) is stored as before.
- **Mixed shapes are tested in** `tests/integration/test_stored_stamps_read_as_aware_utc.py`.
- **The migration's own test** seeds its corpus through the real writers, which no longer stamp naive.
  Its `_the_old_code()` swaps the code of `now_utc` for a naive now, so a writer that 8a moves to
  `now_utc()` keeps seeding the old digits. One moved to `datetime.now(UTC)` would not.

### PR 8 — Writers stamp aware UTC: services, backends, events, scripts

Scope: every remaining `datetime.now()` and uncalled `datetime.now` — instants, the Habit, Event and
Choice completion clocks in `_STAMP_SPECS`, `now_local()` in
`timestamp_helpers` (an instant writer through `EntityTimestampMixin`), hand-built
`datetime.now().isoformat()` Cypher parameters, duration timers (`time.perf_counter()` where only
one call's elapsed time matters); any `datetime.combine` and `datetime.min`/`max` left without a zone;
`strptime` without one. (The per-user analytics nodes' writers, which passed a naive
`occurred_at` into `datetime($occurred_at)`, are not in this scope: they were deleted with the
nodes on 2026-10-22, and the habit analytics they kept are now read from `HabitCompletion.completed_at`.)

**The row runs as two (2027-01-01), 8a then 8b.** PR 7's census counted 133 naive-now sites left: 74
in 45 files for 8a and 59 in 30 files for 8b. They were sorted by file name and not read site by site,
so each row reads its own before it changes one. Two PRs, not one: 8a changes what is stored and needs
the forced-zone runs; 8b stores nothing new and judges each site between a timer, an instant and a
calendar value.

- **8a — stored instants.** The writers whose value reaches the graph: the service and backend
  stamps, the `_STAMP_SPECS` clocks, `now_local()` through `EntityTimestampMixin`, hand-built Cypher
  parameters, scripts that write. Each writer keeps its storage shape (R5). The unit is the field, as
  in § PR 7.
  - **`.timestamp()` on a naive value reads the process clock**, and neither ruff nor a search for
    `now()` sees it. `habit_completion_uid` (`habits_completion_service.py`) derives a **stored uid**
    from it, so its input is made aware and an existing completion's uid is pinned.
  - **`as_stored_clock` retires here.** `from_wall_clock` returns aware UTC, and the day bounds are
    aware. That moves their callers together: `ClientDateTime`, the goal-progress date, a habit's
    `completed_at` and `last_completed`, the report periods and the Cypher window bounds.
  - `save_vision` (`lifepath_core_service.py`) is this row's; `designate_life_path` already stamps
    aware.
- **8b — the rest.** Duration timers to `time.perf_counter()`, the ages a cache or a worker keeps to
  `time.monotonic()`, `generated_at`, `strptime`, and `datetime.combine` / `min` / `max` without a
  zone. It ends at the acceptance below.
  The sites left to it are 51, in 24 files, and each was read: none of their values reaches the graph
  ([§ Left by PR 8a](#left-by-pr-8a)).

**A calendar wall-clock value is not an instant.** A day plus a local time stays without an offset
(§ Standing conventions), so 8b reads each site below before it changes one:

- Ruff has no rule for `datetime.combine`: those sites are found by an AST walk, not by `DTZ`. Of 30
  calls on 2027-01-01, 27 build a wall clock, one is made an instant where it is built
  (`_CompletionMixin.track_habit`, through `from_wall_clock`), and two pass a zone
  (`timestamp_helpers`).
- `DTZ` does hit seven calendar values in `core/`: the DSL's `@when` and an Obsidian line's due date
  (`DTZ001`), and a time of day read with `strptime(…).time()` (`DTZ007`).

A `DTZ` hit on a calendar value is never given a zone to quiet the rule. It is written in a form that
says what the value is (`datetime.combine(day, time.min)`, `time.strptime`), or exempted with its
reason where there is no such form.

**Measured 2027-01-01** (`uv run ruff check --select DTZ <tree>`):

| Tree | Hits | By rule |
|---|---|---|
| `core` | 157 | 150 `DTZ005`, 4 `DTZ001`, 3 `DTZ007` |
| `adapters` | 18 | 18 `DTZ005` |
| `ui` | 0 | — |
| `services_bootstrap` | 0 | — |
| `scripts` | 7 | 4 `DTZ005`, 2 `DTZ001`, 1 `DTZ006` |

The 33 uncalled `datetime.now` factories of § PR 7 are not among them: `DTZ005` flags a call. After
PR 7: 119 in `core`, 16 in `adapters`, 7 in `scripts`. After PR 8a: 48 in `core` (41 `DTZ005`, 4
`DTZ001`, 3 `DTZ007`), 7 in `adapters` and 6 in `scripts` (3 `DTZ005`, 2 `DTZ001`, 1 `DTZ006`).
After PR 8b: 0 in `core`, `adapters`, `ui` and `services_bootstrap`, and 3 in `scripts` (2 `DTZ001`,
1 `DTZ006`; § Left by PR 8b).

**Acceptance:** `uv run ruff check --select DTZ core adapters ui` and the AST check for uncalled
`datetime.now` / `date.today` references read 0 (exempting the zone-reading lines in
`timestamp_helpers`, and a calendar value with its reason beside it); the forced-zone integration
suite passes.

#### Left by PR 8a

- **What moved.** 82 of the 133 sites: the 74 sorted into 8a, and eight of 8b's. Three of the eight
  were read and found to be stored: the `generated_at` / `calculated_at` of the knowledge and
  life-path analyses, which an activity report keeps inside its `metadata`. A fourth,
  `PathStep._substance_cache_timestamp`, is a field the mapper would store and does not: no caller
  writes a scored `PathStep`. Three are answers in files the row
  already edited, and one was in code with no caller. None of the 74 went the other way.
- **One way to stamp, one way to bound a day.** `now_local`, `as_stored_clock`, `stored_day_bounds`
  and `EntityTimestampMixin`'s `use_utc` switch are gone. `local_day_bounds(day, zone, last_day=None)`
  gives a day's or a run of days' instants, aware UTC, and every window bound is built by it.
  `from_wall_clock` returns aware UTC. Abandoned code that stamped or read a naive value was
  deleted: `UserProgress.with_updated_progress` and `with_mastery`, `generate_progress_uid`,
  `generate_embedding_uid`.
- **The storage shapes are as they were (R5)**, read raw in
  `tests/integration/test_writers_stamp_aware_utc.py`: the real writers run in a process on
  `Asia/Bangkok`, and each property is checked for its type, its offset and the moment it names.
- **A completion's uid is the instant's.** `habit_completion_uid` reads its input through `as_utc`:
  one uid for an offset-less, an aware and a `+07:00` value, in any process zone, pinned as a literal.
- **Answers changed at the calendar's edge.** A client's datetime within its offset of it
  (`9999-12-31T23:59` west of UTC) names no moment in UTC, and is refused as that field's error;
  a goal-progress date there is refused as one that does not parse, and a habit completion's date
  as out of range (400, where the mapper's refusal was a 500).
- **`habits.track_habit` reads a time without an offset in UTC**, where `ClientDateTime` reads one on
  the user's clock. The two rules are as they were.
- **An early run of § PR 9's instrument**, over all 460 integration files: the pin taken out, the
  process on `Asia/Bangkok`, and every stored instant and every query parameter read raw after each
  test. It reported no writer in `core/`, `adapters/` or `scripts/` that stamps the process clock. One
  app writer stores a value without an offset: the vault door, for a note's authored offset-less
  `completed_at`, which it stores as written (unchanged by ruling). The other lines are test seeds,
  values a test passes in, and the migration's own corpus. Put one writer back to naive
  (`save_vision`), and the instrument names its property and its line.
- **For PR 9.** 46 integration files and 57 others under `tests/` call a naive `datetime.now()`, the
  shared seeds among them (`tests/integration/conftest.py`, `_revision_rig.py`,
  `user_entry/conftest.py`). Without the pin two kinds fail. Seven integration modules assert that the
  process clock is UTC's: `test_analytics_goal_metrics_read_the_goal`,
  `test_calendar_day_completions_one_read`, `test_event_and_choice_fields_reach_their_readers`,
  `test_goal_and_task_fields_reach_their_readers`, `test_habit_completion_bare_day_in_user_zone`,
  `test_habits_offered_when_due_and_not_done`, `test_schedule_free_minutes_are_what_the_events_leave`.
  And two seed an insight's expiry as a naive hour ago, which is hours ahead on a clock east of UTC:
  `test_insights_page_truthful_reads`, `test_insight_native_stamps`. The rest of the tier passes.
  With the default zone on Bangkok (`SKUEL_TIMEZONE`) four tests of `test_habit_consistency_window`
  fail, because their rows are seeded at 23:00 UTC, which is the next day there.
- **For 8b.** What is left: timers and cache ages (`metrics_cache`, `search_router`,
  `embedding_worker`, `ingestion/batch.py`, `ingestion/validator.py`, `schema_service`,
  `system_service`), and stamps an answer carries (`_path_analysis_mixin`, `analytics_api`,
  `graph_context`, `lp_position`, the `generated_at` of four services). Each answer's stamp gains
  `+00:00`.

#### Left by PR 8b

- **What moved.** The 51 sites, in 24 files, and the seven calendar values. 13 time one call and read
  `time.perf_counter()`. Four measure two ages and read `time.monotonic()`: the schema cache's, and the
  embedding worker's uptime. Neither mark is shown as a moment. 34 are instants and read `now_utc()`,
  the metrics cache's three among them, which are answered as moments and never subtracted.
- **Nothing stored changed**, and each answer's stamp gains `+00:00` and nothing else.
- **PR 9 writes no `DTZ` exemption in `core/`, `adapters/` or `ui/`.** The seven calendar values are
  written in forms the rules do not flag: `datetime.combine(day, time(h, m))` for `@when` and for an
  Obsidian due date, `time.strptime` (Python 3.14 and later) for a time of day.
- **`combine`, `min` and `max`.** 34 `datetime.combine` calls after the row: 31 build a wall clock that
  only wall clocks meet, one becomes an instant where it is built (`_CompletionMixin.track_habit`),
  and two pass a zone. `calendar_service` takes only the time of day of `datetime.min` / `max`; the
  other `min` / `max` carry a zone.
- **The uncalled check** (`tests/unit/test_uncalled_clock_references.py`) reads `datetime.now`,
  `utcnow` and `datetime.today` as well as `date.today`. It reads 0.
- **`time_machine` moves neither `time.monotonic()` nor `time.perf_counter()`** (3.6.0). A test that
  expires a monotonic age replaces the module's clock (`tests/unit/test_ages_outlive_the_wall_clock.py`).
  On Linux `time.monotonic()` does not count the hours a laptop sleeps, so the schema cache's 30
  minutes and the worker's uptime are of waking time.
- **For PR 9: clock readers neither ruff nor a search for `now` sees.** None writes to the graph or to
  an answer. With the pin out:
  - `core/utils/logging.py`: both `TimedRotatingFileHandler(when="midnight")` files roll at the host's
    midnight (17:00 UTC on `Asia/Bangkok`) and are named for the host's day, while each line inside is
    stamped in UTC. `utc=True` keeps both as they are. The formatter (`time.gmtime`) and structlog's
    `TimeStamper` are UTC whatever the host's zone.
  - Scripts that `./dev` runs on the UTC day (it exports `TZ=UTC`) read the host's, as they do today
    when run by hand: `date.today()` in `chrome_gate.py`, `detect_bloat.py`,
    `standardize_pattern_frontmatter.py` and the relationships demo, and `add_frontmatter.py`'s
    `fromtimestamp(…)` (`DTZ006`), a file's `updated:` day. Its sibling `docs_freshness.py` asks
    `default_zone()`.
  - `generate_graph_contract.py`'s two `datetime(2000, 1, 1)` (`DTZ001`) are probe values whose key
    names alone are read.
  - No code sleeps until an hour of the day. Every `.timestamp()` is taken from an aware value, and a
    file's modification time is an epoch number.

### PR 9 — The pin comes out, the guards go in

Scope: remove the pin, its driver-factory assertion and `STORED_INSTANT_CLOCK` (the helpers keep
the UTC reading; `as_utc` keeps reading a naive value as UTC). **The applied-record check stays** —
a data-version guard, not the process pin R8 retires: a restored pre-PR-4 snapshot, a reverted
migration, or any populated graph never migrated, is refused rather than read as UTC and mixed with
true-UTC writes. Enable ruff `DTZ` for `core/`, `adapters/`, `ui/` in `pyproject.toml`, with the
uncalled-reference check in the lint; a forced-zone guard (America/Vancouver and Asia/Bangkok) over
the cooldown, a share's relative time, today and overdue, and a day-of-instant read. Rewrite the
CLAUDE.md lines that state the pin, and read Pattern 10 and Key Rules #17/#18 against the code once
more (PR 8a took the naive invariant out of them).

**Before it merges (2027-01-01).** The development laptop has been on `Asia/Bangkok` (UTC+7) since
2026-11-06. A naive writer that rows 7 to 8b missed would put digits seven hours ahead into the
graph on the first run without the pin. So the PR shows two things:

- The unit tier and then the integration tier, each whole, under `TZ=Asia/Bangkok` and under
  `TZ=America/Vancouver`, in a process that really runs in that zone: `tests/conftest.py` and
  `./dev` both set `TZ=UTC` while the pin stands.
- A throwaway instrument (not a new standing check) that reads, after each integration test, the
  instants the test wrote and did not seed. A stamp that records the present moment (a `created_at`, a
  completion made now) fails when it is not within minutes of UTC now. A derived one, such as an
  expiry (`core/models/auth/session.py`) or a past day's completion, is checked against the offset its
  writer applies. The instrument is first proved to fire, by making one writer naive.

**Acceptance:** `uv run ruff check --select DTZ core adapters ui` and the uncalled-reference check read
0 with no exemption beyond the zone-reading lines (8b left no calendar value to exempt); the
forced-zone guards pass; the two runs above are in the PR.

#### Left by PR 9

- **The pin** was called in 64 files, 59 of them under `scripts/` (25 migrations). With its check gone,
  `open_async_driver` did nothing `AsyncGraphDatabase.driver` does not, so it went too, and its module,
  which holds the applied-record guard alone, is `data_version_guard.py`. With the constant gone,
  `to_wall_clock` was `shown_in` by another name, and went.
- **`DTZ` covers every tree but `tests/`**, wider than the three trees of the scope above: a script that
  lost the pin has nothing else to catch its next naive stamp. Ten hits in six scripts were corrected.
  The uncalled-reference check is SKUEL038, over the same trees.
- **`scripts/migrations/` is outside a whole-tree run of either** (`./dev quality`, CI): ruff's
  `exclude` and the SKUEL linter's `EXCLUDED_PATH_PREFIXES` leave it out. Ruff reads a migration when it
  is committed, because the pre-commit hook names each staged file; SKUEL038 never does. Read by hand on
  2027-01-01, its 25 Python files have no `DTZ` hit and no uncalled reference.
- **The forced-zone guards**, each in a process on UTC, America/Vancouver and Asia/Bangkok: the cooldown
  (`test_report_cooldown_in_any_process_zone.py`, the two zones off UTC), a share's relative time with
  every other instant a page shows (`test_stored_instant_display_golden.py`), today and overdue
  (`test_calendar_today_in_zone.py`, `tests/unit/test_calendar_days_in_zone.py`), and the day of an
  instant (`test_instant_days_in_zone.py`, `tests/unit/utils/test_timestamp_helpers.py`).
- **Tests.** Fourteen modules leaned on the pin: the nine PR 8a named, two in the unit tier that
  compared a naive now with an aware one, and three that hand a naive now to a reader that takes it for
  UTC (`test_report_counters_from_writers.py`, `test_habits_completion_service.py`,
  `test_goals_analytics_pipeline.py`). Two of those three fail only at some hours of the day, so a run in
  a zone at one moment does not show them: run the files that read a naive clock at each third hour.
  `tests/` still calls a naive `datetime.now()` or `date.today()` 486 times in 112 files.
- **A script's console lines show the host's time.** A script does not call `setup_logging()`, so
  structlog's own default stamps them on the host's clock, with no offset. Nothing is stored from them.
  The app's log lines and files are UTC.

### Close — the walk-through (laptop)

On the laptop, on `main` with PR 9 running: § Verification (no laptop check was pending). It passed
on 2027-01-02, and the close PR marked ADR-089 implemented and moved this document and the case file
to `done/`, with every inbound reference.

**Acceptance:** § Verification.

---

## Non-goals (this arc)

- One storage shape for instants (R5).
- A prompt when the device's zone differs from the chosen one (R2).
- Logs — already UTC.
- The local Docker sandbox (R7).
- Authored days and offsets, and diagnostic JSON-nested stamps no code compares (R6).

## Standing conventions that bind every PR here

- **A forced zone, or the test proves nothing.** CI and the testcontainer run UTC. Force `TZ` with
  `monkeypatch.setenv` and `time.tzset()`, and restore both; from PR 4, a test that needs the
  unpinned behaviour forces the zone after import.
- **A stored `datetime` is an instant; a calendar value is a `date` or a LOCAL TIME.** A calendar
  value is never converted to UTC; an instant is never stored as a wall clock.
- **A new stamp.** Before PR 4, a new stored stamp property or writer is added to § Stored instants
  (a line under the table) so PR 4's rule table includes it — the script stops on an unclassified
  one. From PR 4, a new instant writer uses `now_utc()`
  and a new reader compares through `as_utc()`.
- **Every AuraDB write** needs Mike's explicit OK in that session with counts first, and none
  happens from the cloud; one write per script; never re-run a script that wrote.
- **Checks, in order, per commit:** `./dev format`; `./dev quality` (0 MyPy errors); the targeted
  unit tests and the real-Neo4j integration tests the change touches (`./dev test-unit -k …`,
  `./dev test-integration -k …`; the full integration suite runs sharded, `-n 2 --dist loadfile`);
  `./dev health` before `git add` or after the commit, never between; `./dev docs-links` after
  `git add`; `uv run ruff format --check .` before each commit, the commit gated on
  `${PIPESTATUS[0]}`. A check whose tool is missing in the cloud (the CVE audit's `osv-scanner`
  inside `./dev quality`) is named in the PR and left to its CI job.
- **Before the first Codex summon,** sweep every sibling of each change — the same pattern
  elsewhere, the same mechanism one layer up or down — and every comment or doc the change makes
  false; confirm the final commit is the pushed head.
- **Review and merge** per `docs/development/PR_WORKFLOW.md`: the review of a PR is requested from
  the laptop with `scripts/request_codex_review.sh <PR#>` after the final push (`<PR#> 540`, then
  `--resume`, keeps waiting on the same head; any push needs a fresh review); a PR opened by a cloud
  session is reviewed the same way, by its number, and the cloud session hands the number back;
  nobody posts `@codex review`. A fix or a reasoned rejection for every finding, then a PR-side
  consideration note, then the `scripts/apply_codex_considered.sh` line the review prints (never a bare label edit), then
  `gh pr merge <PR#> --squash --delete-branch` (never `--admin` or `--auto`), confirmed with
  `gh pr view <PR#> --json state,mergeCommit`. The ledger-row commit comes right after the PR is
  opened, before the first summon: a clean verdict labels the PR at once, and any later push drops
  the label. `main` merges only a branch that is up to date with it: when a row's branch falls
  behind, merge `origin/main` into it, push, and request the review again (the push dropped the
  label). **The verdict is Codex's, the standard review; CodeRabbit and Kody review only on
  request.** When Codex answers with its usage-limit refusal (the script's exit 1, with the
  CLI's own lines), a review of the final head asked of CodeRabbit or Kody stands in, and the
  consideration note says so (`PR_WORKFLOW.md` § When Codex has no verdict to give); when no reviewer has read the
  final head, return BLOCKED.
  PR 4 is the exception to autonomous merge: it merges in the deploy sitting.
- **Test craft for this arc:** seed stamps through the real writers, never hand-written Cypher that
  resembles them; a mixed-shape test reads the raw property back and asserts its type, so it pins
  its own premise; prove a fix red by restoring the one changed file from `origin/main` and
  re-running.

## Running the arc locally (from PR 3)

**Ruled 2026-09-28 (Mike):** cloud runs cost more than local ones, so from PR 3 the arc runs from
Mike's terminal — **one row per fresh local Claude Code session**, which Mike opens and starts with
the kickoff below. PRs 1–2b ran in the cloud; § Running the arc in the cloud stays as their record
and as the runbook for any future cloud run. Everything else in this document binds a local session
as it bound the cloud: the per-PR sections, § Standing conventions, the fixed branch names
(`claude/utc-arc-pr-<row>`, so a row's open PR stays findable), the ledger.

**From 2027-01-01 (Mike): one orchestrator session runs the remaining rows**, as
[Working Through an Arc](../../development/ARC_WORKFLOW.md) § Orchestrator mode in detail describes:
a fresh builder per row, which stops before the merge; the orchestrator verifies and merges. What
this section says of a local session holds for a builder, with two differences: the live graph is
read-only for it, and its questions go to the orchestrator. The close waited on Mike's walk-through.
The kickoff at the end of this section stays as the record of how rows 3a to 6b ran.

**What a local session may do itself.** It runs on the laptop, with Mike's `.env`, the graph and a
browser, so it can do a PR's **(laptop)** items where they are safe, and asks Mike for the rest:

- Read-only AuraDB queries need no OK.
- A live check runs the PR's branch on a second port (`:8001`) against AuraDB and never restarts
  Mike's `:8000`. Before PR 4 the laptop's clock is the stored clock, so a branch run writes the
  same laptop-clock stamps the migration expects (the cloud's UTC-VM hazard does not arise). **No
  process that writes runs the PR 4 code against AuraDB before `--confirm`** (§ Migration contract
  step 7).
- Every AuraDB write still needs Mike's explicit OK in that session, with counts first; one write
  per script; never re-run a script that wrote.
- A check that needs Mike's eyes (a browser at 375 px, "after 17:00 local" on his own `:8000`) is
  asked of him, and its result goes into the row's Laptop cell.

**Stops become questions.** What the runner's stop conditions guarded is now asked of Mike in the
session, in prose: a ruling, a design decision this document does not settle, anything destructive,
a final head no reviewer has read, red CI the session cannot fix. PR 4 stops before merging, titled
`[awaiting sitting]`; the sitting is its own local session (§ PR 4 hand-off and the sitting).

**The kickoff** (Mike pastes it into a fresh session, filling in the row and any results):

> Execute row `<row>` of `app/docs/roadmap/done/utc-instants-arc.md` as a local session (§ Running the
> arc locally). Read the whole document first; its § Standing conventions bind you. Laptop results
> to record in the ledger: `<… | none>`. Work on the branch `claude/utc-arc-pr-<row>` from an
> updated `origin/main`, or continue its open PR. Census before the first edit, and re-verify every
> symbol the PR section names (line numbers are hints). Do the section's (laptop) items yourself
> where § Running the arc locally allows, and ask me for the rest. Open the PR, make the ledger-row
> commit, run the Codex loop to a considered clean verdict, and merge when CI and the Codex gate are
> green — except PR 4, which stops before merging for the sitting. Ask me in prose when a question
> only I can answer comes up. End by telling me what the next row should know, and edit this
> document in your PR if it changes how the next row should proceed.

## Running the arc in the cloud

**Ruled 2026-09-27 (Mike):** the arc runs from a Claude Code cloud session (claude.ai/code), and
Mike does not reset context between PRs. An **arc runner** session gives each PR its own
fresh-context subagent and manages the sequence, outside Mike's direct view. The fresh context is
what the per-PR reset bought — each PR starts from this document and the repository, never from a
conversation — so the runner keeps it.

### What stays on the laptop

A cloud session is a fresh clone on an Anthropic-hosted VM. It has the repository (this document,
`CLAUDE.md`, `.claude/`), Docker (so the integration suite's Neo4j testcontainer runs) and `gh`. It
does not have Mike's local memory, the gitignored `app/plans/`, his `.env` or keyring, his vaults,
or a browser. `gh` is not preinstalled there (the first cloud session, 2026-09-27): the setup script
installs it, and `/web-setup` supplies the login it uses. And by rule it has **no route to AuraDB**:

- **The cloud never connects to AuraDB** — no AuraDB host in the environment's network access, no
  AuraDB credentials in its variables, no app or script run against the daily graph. The VM's clock
  is almost certainly UTC: a stamp it wrote before PR 4 would be a UTC-clock value in a laptop-clock
  corpus, which the migration could not tell apart (R3's residual, grown). A cloud environment's
  variables are also visible to anyone who uses it, and every AuraDB write needs Mike's OK anyway.
- Four kinds of step therefore belong to the laptop. They are marked **(laptop)** in each PR's
  acceptance and tracked in the ledger's **Laptop** column:
  1. **Live checks** — anything that needs the running app on AuraDB or a browser: a page as
     linguistic76, "Use this device's time zone" in a Bangkok-emulating browser, a 375 px view,
     "after 17:00 local".
  2. **AuraDB writes** — PR 2a's preference clear (a gate: PR 2b waits for it); PR 4's migration;
     PR 4's post-migration embedding check (and the optional re-embed, which also needs Mike's OK
     for the OpenAI calls).
  3. **The PR 4 sitting.**
  4. **The close** — the arc-close walk-through.

A PR merges on its cloud acceptance: tests, `./dev quality`, CI, and a considered Codex verdict. Its
laptop checks run on `main` on the laptop — by Mike, or by a local Claude Code session — whenever he
likes, and all pending ones before the PR 4 sitting (§ PR 4 hand-off); a failed one becomes a fix
PR, written by the runner. `main` accepts changes only through a PR with both gates green, so laptop
results reach the ledger through the next cloud PR: Mike tells the runner what passed, and the next
subagent's ledger commit records it in the Laptop column with the date.

### Branches and in-flight state

Every row has a fixed branch, `claude/utc-arc-pr-<row>` (`claude/utc-arc-pr-2a`; the `claude/`
prefix is one the cloud's git proxy always accepts), so a row's open PR can always be found:
`gh pr list --state open --head claude/utc-arc-pr-<row>`. The ledger on `origin/main` records what
has merged; what is **in flight** lives on the open PR — a subagent that stops for Mike leaves a PR
comment beginning `BLOCKED:` with the question, and a prepared PR 4 carries the title prefix
`[awaiting sitting]`.

### The arc runner

The runner is a thin session: it never edits code itself. Each turn of its loop:

1. `git fetch origin` and read this document's ledger on `origin/main`. The ledger, never the
   conversation, says where the arc is; after an auto-compaction, a usage-limit pause or a reopened
   session, the runner reads it again.
2. Take the first row whose Status is not merged, and look for its open PR on its fixed branch.
   - An open PR with a `BLOCKED:` comment Mike has not answered, or PR 4 marked `[awaiting sitting]`,
     is a stop: say so and wait.
   - The **close** row is Mike's: stop and tell him the walk-through is ready.
   - PR 2b does not start until Mike has reported the PR 2a preference clear done.
   - PR 5 does not start until Mike has reported the PR 4 sitting done.
3. Spawn **one** subagent (the Agent tool, in the foreground, one row at a time) with the PR kickoff
   prompt below — filling in the row, whether an open PR exists to continue, Mike's answer to its
   `BLOCKED:` question if there was one, and any laptop results or deploy news for its ledger
   commit. It starts with a fresh context.
4. When it returns, **verify from the repository, not the report:** `gh pr view <N> --json
   state,mergeCommit,title`, the ledger on `origin/main`, the PR's checks. The expected end states
   are merged (with the ledger row updated on `main`), open with a `BLOCKED:` comment, or — PR 4
   only — open, green, Codex considered, and titled `[awaiting sitting]`. Anything else is a stop.
5. Tell Mike in a few lines: the row, what changed, its laptop checks, anything surprising. After PR
   2a and after preparing PR 4, say plainly what Mike must now do on the laptop. Then the next row.

**Stop conditions.** The runner stops, says why in plain words and waits for Mike. If the session
goes idle meanwhile, Mike reopens it from claude.ai/code and answers; the runner re-reads the ledger
and the open PRs and continues.

- A subagent returns **BLOCKED**, or a `BLOCKED:` comment is unanswered.
- PR 2a has merged and its preference clear is not yet reported; PR 4 is prepared; the next row is
  the close.
- No reviewer has read a PR's final head: Codex gave no verdict, and neither CodeRabbit nor Kody,
  asked in its place, read it (`PR_WORKFLOW.md` § When Codex has no verdict to give).
- CI is red and the subagent could not fix it within its PR.
- The repository and a report disagree.
- A PR would change a founder ruling (R1–R8), or this document beyond its own row, the Status and
  Laptop cells of earlier rows it was told to record, a split of its own row into sub-rows, and the
  notes it leaves the next PR.

**Lessons for a future cloud run** (the first run's end, 2026-09-28): in the cloud image Node 22
comes first on `PATH`, so `n 24` alone does not switch versions — the setup script puts
`/usr/local/bin` (where `n` installs) first for `npm ci`, and a session does the same before
`./dev css-prod` or `./dev test-js`; the Docker daemon has to be started
by hand; and GitHub's GraphQL API is blocked, so the GraphQL-backed `gh pr …` commands (`create`,
`view`, `checks`, `merge`) fail and only `gh api` REST calls work. `request_codex_review.sh` and
`apply_codex_considered.sh` already use `gh api` REST throughout; the `gh pr …` steps would need
REST equivalents. The cloud proxy also refused branch deletion.

### PR 4 hand-off and the sitting

PR 4's row session — a local session since PR 3 (the runner, in a cloud run) — takes PR 4 through
code, tests, a clean Codex verdict and green CI, titles it `[awaiting sitting]`, **does not merge
it**, and stops. Main requires a branch to be up to date
before it merges (strict status checks), so the sitting is prepared while the app still runs:

1. **Before the sitting (app running):** Mike runs every pending laptop check; any failure becomes
   a fix PR (a local session). When they pass, a local session brings PR 4 up to date with `main` and
   takes it through CI and Codex again if the head moved. From then until the sitting ends, **nothing else
   merges** (Renovate included).
2. **The sitting** runs on the laptop in a local Claude Code session, with Mike present for the
   snapshot, the OK on counts and the restart. Its kickoff: *"Run the PR 4 deploy sitting in
   `docs/roadmap/done/utc-instants-arc.md`: § Migration contract step 7, then the post-migration
   embedding check, then the ledger PR."* If PR 4's head moves after the census, the census runs
   again.
3. **The ledger PR:** with the app running again, the local session opens a docs-only PR recording
   PR 4 as merged and deployed and the laptop results, and takes it through the Codex loop
   (summoned explicitly — a docs-only gate passes without a verdict). PR 5's session starts after it.

### One-time setup (Mike)

0. **Merge PR 0b** (this runbook) — the runner follows `origin/main`, so the runbook must be there.
1. **Connect GitHub as yourself.** Run `/web-setup` from a local Claude Code terminal session: it
   hands your own `gh` login to cloud sessions. The review of a PR is requested from the laptop
   with `scripts/request_codex_review.sh <PR#>`: a PR opened by a cloud session is reviewed the
   same way, by its number, and the cloud session hands the number back; nobody posts
   `@codex review`.
2. **Create a cloud environment** for the repository: network access **Trusted** (the default — do
   not add the AuraDB host); no secrets among its environment variables; this setup script, which
   warms caches:

   ```bash
   command -v gh >/dev/null || (apt-get update && apt-get install -y gh) || true
   command -v uv >/dev/null || pip install uv
   if [ -d app ]; then (cd app && uv sync); fi
   if [ -d app ] && ! node --version 2>/dev/null | grep -q '^v24'; then
     npm install -g n && n 24 || true
   fi
   export PATH="/usr/local/bin:$PATH"   # n installs Node 24 here; the image puts Node 22 first
   if [ -d app ]; then (cd app && npm ci) || true; fi
   docker pull "$(grep -oE 'neo4j:[0-9]{4}\.[0-9]{2}\.[0-9]+' infrastructure/docker-compose.yml | head -1)" || true   # the pin
   ```

3. **Start a cloud session** on the repository in **Auto** permission mode (so the runner does not
   stall on prompts) and paste the runner prompt. Leave it running and come back when it stops — from
   the web or the phone.

The first row the runner takes (PR 1) begins by confirming the environment, and stops if any check
fails: `gh api user --jq .login` prints `linguistic76`; a push of its `claude/utc-arc-pr-1` branch
succeeds; `./dev test-unit` and one integration test pass (if the testcontainer will not start, the
arc's integration tests rest on CI's Integration Tests job, and the PR says so); `./dev css-prod`
and `./dev test-js` run (PRs 2a and 3 change pages, and CI checks the committed CSS is fresh).

### The runner prompt (Mike pastes it once)

> You are the arc runner for `app/docs/roadmap/done/utc-instants-arc.md`. Read the whole document, then
> follow § Running the arc in the cloud exactly: loop over the ledger on `origin/main` and the rows'
> open PRs, one row at a time, each in a fresh subagent given the PR kickoff prompt; verify each PR
> from the repository; stop on any stop condition and tell me why in plain words; prepare PR 4 and
> stop without merging it. Never edit code yourself, and never connect to AuraDB. For this arc you
> and your subagents are authorized to: create and push the `claude/utc-arc-pr-*` branches and open
> PRs from them; hand each PR's number back for its Codex review, which is requested from the
> laptop with `scripts/request_codex_review.sh <PR#>` (nobody posts `@codex review`); post
> consideration notes; apply the `codex-considered` label (through
> `scripts/apply_codex_considered.sh`); update a row's branch from `main` when it falls behind; and
> squash-merge each row's PR with `gh pr merge --squash --delete-branch` once CI Gate and the Codex
> Review Gate are green — never `--admin` or `--auto`, and never PR 4. Use `gh`, not the GitHub
> connector.

### The PR kickoff prompt (the runner gives it to each subagent)

> Execute row `<row>` of `app/docs/roadmap/done/utc-instants-arc.md` (continuing open PR `<#N | none>`;
> Mike's answer to its `BLOCKED:` question: `<answer | none>`; laptop results and deploy news to
> record in the ledger: `<… | none>`). Read the whole document first; its § Standing conventions
> bind you. From the repository root run `git config core.hooksPath app/scripts/git-hooks`, then
> work in `app/` on the branch `claude/utc-arc-pr-<row>` — continuing the open PR if there is one,
> else branching from an updated `origin/main`. Census before the first edit, and re-verify every
> symbol the PR section names (line numbers are hints). Do everything the section asks that the
> cloud can do. Never connect to AuraDB or run the app or a script against it: list the section's
> (laptop) items for the ledger instead. Open the PR, then make the ledger-row commit (Status and
> Laptop cells; record the results you were given), then run the Codex loop to a considered clean
> verdict. Merge when CI and the Codex gate are green, with `gh pr merge <N> --squash
> --delete-branch` — never `--admin`, never `--auto` — except PR 4, which you never merge: title it
> `[awaiting sitting]` and return. If Codex has no verdict to give, ask CodeRabbit or Kody for a
> review of the final head; if no reviewer has read it, return BLOCKED. If a question only Mike can
> answer comes up — a design decision this document does not settle, a ruling, anything destructive —
> do not guess: push what you have, post a PR comment beginning `BLOCKED:` with the question, the options and your recommendation, leave the
> PR unmerged, and return BLOCKED. Otherwise return a short report: PR number, merge commit, what
> changed, the laptop checks, and anything the next PR should know — and if that changes how the
> next PR should proceed, edit this document in your PR.

## PR plan (contract)

Rows are in execution order. PR 0b merges before the runner starts. PR 1 depends on nothing. PR 2b
requires PR 2a merged and its preference clear done on the laptop; it runs as two sub-rows, 2b1
then 2b2 (§ PR 2b). PR 3 requires PR 2b — both sub-rows —
(its helpers take a zone and follow the type rule); it runs as two sub-rows, 3a then 3b (§ PR 3).
PR 4 requires PR 2b and PR 3, both sub-rows of each — the pin turns
every host-local day it finds into the UTC day — and is merged and deployed in one laptop sitting
before 2026-11-01 (R4), after every pending laptop check has passed and with nothing else merging
meanwhile. PRs 5 and 6 require PR 4 deployed; PR 6 runs as two sub-rows, 6a then 6b (§ PR 6). PR 7 requires PRs 5 and 6, both sub-rows (readers accept aware values before writers produce them),
and runs after row D, which opens the stretch the orchestrator runs (§ Running the arc locally).
PR 8 requires PR 7 and runs as two sub-rows, 8a then 8b (§ PR 8); PR 9 requires both; the close
requires PR 9. The **Laptop** column lists each row's laptop steps and their state (pending / done
with a date; — for none).

| PR | Scope | Acceptance (live case) | Laptop | Status |
|----|-------|------------------------|--------|--------|
| 0 | This document + ADR-089 + the case file, MOC and INDEX rows (docs only; summon Codex explicitly) | Merged; `./dev docs-links` and the skills validator clean | — | merged #1431, 2026-09-27 |
| 0b | The cloud runbook: § Running the arc in the cloud, the laptop split, the fixed branches, the process rules, the close row (docs only) | Merged; the runner and kickoff prompts stand alone | — | merged #1432, 2026-09-27 |
| 0c | Runbook fixes from the first cloud session: `gh` installed by the setup script, the GitHub actions authorized in the runner prompt, a branch behind `main` (docs only) | Merged | — | merged #1433, 2026-09-27 |
| 0d | Back to local sessions from PR 3: § Running the arc locally and its kickoff; the cloud run's lessons (docs only) | Merged | — | merged #1438, 2026-09-28 |
| 1 | Pre-flight: insights crash, raw temporal parameters (embodiment), event days, the unwritten `rescheduled_at`, goal-event arithmetic; `as_utc()` | Insights served over a native `created_at`; a non-zero embodiment rate (red before); today's event counts | live insights load (`/api/insights/active`) — done 2026-09-27 (20 live insights, as linguistic76) | merged #1434, 2026-09-27 |
| 2a | `SKUEL_TIMEZONE`; the user's zone in Settings (list + "Use this device's time zone"); the hard-coded `"UTC"` defaults; the six stored values nulled; the request's zone read from the graph; zone helpers | A bad name refused; a new user follows the default; boot refuses a bad default | the preference clear (`scripts/migrations/clear_unchosen_utc_timezone_2026_09.py`: census, then `--confirm` with Mike's OK on the count) — a gate before 2b — done 2026-09-27 (Mike reported: "six users cleared, confirmed"); Settings lists the zones — done 2026-09-27; a Bangkok-emulating browser saves Asia/Bangkok in one click — done 2026-09-27 (Mike: the app saved the change to Asia/Bangkok; set back to the SKUEL default after, for linguistic76 and mfan0110); 375 px — done 2026-09-27 | merged #1435, 2026-09-27 |
| 2b1 | `core/`: every calendar site asks the zone (uncalled `date.today` included); calendar-day counts; the type rule; `core/`'s `datetime.now()` classified; day-to-instant widenings; the named user's zone (vault sync, report periods); `DTZ011` on over `core/` | Forced-zone unit tests (UTC process; a Vancouver default user at 02:00Z, a Bangkok user at 18:00Z); `DTZ011` and the uncalled-`date.today` check 0 over `core/` | — | merged #1436, 2026-09-27 |
| 2b2 | `adapters/` and `ui/`: every calendar site asks the zone; Cypher `$today`; their `datetime.now()` classified; `DTZ011` and the uncalled check widened to `adapters/`, `ui/` | Forced-zone integration test (UTC process, Vancouver and Bangkok users) | after 17:00 local the Tasks page's Overdue count agrees with the Today page's Overdue section — done 2026-09-27 | merged #1437, 2026-09-27 |
| 3a | `STORED_INSTANT_CLOCK`; `as_utc` and `as_stored_clock` read it; every display of an instant through `shown_in` / `age_of` / `parse_stamp` (neutral) | Golden-file renders unchanged (captured on the parent); each helper pinned under both values of the constant | — | merged #1439, 2026-09-27 |
| 3b | Day-of-instant reads (and hours) through `day_of` / `hour_of`; Cypher windows on instants by the days' bounds on the stored clock (neutral); client doors (`ClientDateTime`, the ingest door) read in the zone | A forced-zone test of the ingest door; the golden files unchanged | the pages read right on `main` (GradeBook, Shared, notifications, an activity report, as linguistic76) — done 2026-09-28 (`:8000` restarted on `main` `3ecd663f4`: the GradeBook, an exchange thread, the notifications and an activity report read as before; the Shared page read a share made at 06:44 as "7h ago", the known pre-cutover skew PR 4 fixes) | merged #1440, 2026-09-27 |
| 4 | The UTC pin, asserted by every driver factory; the applied-record guard (refusals and empty-graph stamp tested); the constant flipped; the migration script — prepared by its row session (local) as `[awaiting sitting]`, merged in the sitting | Tests, CI and Codex green on the unmerged PR | pending checks first — none pending (3b's passed 2026-09-28); the sitting — done 2026-09-28 (Mike present): the Aura on-demand snapshot taken; the census from the branch at 18:06Z (6,863 values: 1,236 to shift, 5,627 to leave, 31 pairs, no stops; hash `e095aab7…`) and Mike's OK; merged `38e420e0f`; `--confirm` applied 1,236 values in one transaction; `--verify` OK (0 rows off their new value, the pairs 7.00 h apart before and together after, 31/31); a fresh census refused; the GradeBook's exchanges, their thread order and every entry's badges unchanged (3 exchanges, 7 items, 79 entries, captured read-only before and after); `:8000` restarted on `main`; a second 14-day report within the hour refused by the cooldown (after #1442 — generated reports had failed at save, a pre-existing bug the check surfaced); a new share read "just now" and its notification the wall-clock time; the embedding check — the 30 stale entities (21 Task, 8 Choice, 1 Habit) re-embedded, hashes cleared first so none was skipped, 0 stale after | merged #1441 and deployed, 2026-09-28 |
| 5 | Readers compare aware values in `core/`, sentinels included; the normalizers collapse onto `as_utc` | Mixed naive/aware sorts and windows; forced-Vancouver unit tests | — | merged #1448, 2026-09-28 |
| 6a | Readers compare aware values in `adapters/`, `ui/`, `scripts/` — the Python side; `day_named` | As PR 5; each fix red on `origin/main` | — | merged #1449, 2026-09-28 |
| 6b | Every Cypher ordering, comparison, `min` / `max` of an instant in `adapters/persistence/` coerces with `datetime()`; the dynamic builders by the type rule | A mixed-shape integration test per live site; the grep finding no raw ordering of an instant | — | merged #1450, 2026-09-28 |
| D | The docs the remaining rows are built from: the 23 skills the cross-reference check called stale, each read against what changed in its docs; ADR-080's pointer to the `AURA-TEMPORARY` knobs; this document (the orchestrator, row 8's split, the field as the unit of change, figures of 2027-01-01) (docs only) | `./dev health-xref` names no stale skill and no missing link; the unit tier and `./dev quality` pass | — | merged #1955, 2027-01-01 |
| 7 | Writers aware: default factories, the parse boundary, the mapper's `+00:00`; opens with the census of what landed since 6b | A mixed column reads back all aware | — | merged #1956, 2027-01-01 |
| 8a | Writers aware, stored instants: services, backends, `_STAMP_SPECS` clocks, `now_local`, `.timestamp()` on a naive value, `as_stored_clock` retired, Cypher parameters, scripts that write | Each writer's stamp reads back aware UTC in the shape it had (R5); the forced-zone integration suite passes | — | merged #1957, 2027-01-01 |
| 8b | The rest: duration timers, caches, `generated_at`, `strptime`, `combine` / `min` / `max`; calendar values written as what they are | `ruff --select DTZ` and the uncalled-reference check read 0, as § PR 8 exempts | — | merged #1958, 2027-01-01 |
| 9 | Pin, its assertion and the constant removed (the applied-record check stays); `DTZ` in the lint; forced-zone guards; Pattern 10 / Key Rules #17–18 / CLAUDE.md | `DTZ` 0, as § PR 9 exempts; forced-zone guards pass; both tiers whole under Bangkok and Vancouver; the instrument that reads each test's stamps | — | merged #1959, 2027-01-02 |
| close | § Verification on the laptop, then ADR-089 implemented and this document and the case file to `done/` (docs only) | § Verification | the walk-through — done 2027-01-02 (Mike ran steps 1 to 4 and reported that it passes) | merged #1960, 2027-01-02 |

## Verification (arc close)

A live walk-through as linguistic76, plus a second account set to Asia/Bangkok:

1. Generate an activity report, then generate again within the hour — the second is refused.
2. Share an entry — the recipient's Shared page reads "just now", and the notification shows the
   wall-clock time.
3. Set the account to Asia/Bangkok with "Use this device's time zone" (a browser emulating Bangkok):
   Today, overdue and habit streaks follow the Bangkok day, and the entry's time reads in Bangkok
   time; switch back and they follow Vancouver.
4. After 17:00 local, a task due today is not overdue in any count.
5. The migration's record is in state `applied` and carries the manifest hash approved in the
   deploy sitting. (The paired-stamp classification check belongs to that sitting's `--verify`:
   `embedding_updated_at` changes on any later re-embed.)
6. `uv run ruff check --select DTZ core adapters ui` and the uncalled-reference check read 0, and the
   forced-zone suite passes under `TZ=America/Vancouver` and `TZ=Asia/Bangkok`.

### Live — 2027-01-02 (every step passed)

Mike ran steps 1 to 4 on the laptop and reported that the walk-through passes. The app ran on `main`
at `02f1f6ee0`, its first run there without the pin, and the laptop was on Asia/Bangkok.

1. The second activity report within the hour was refused.
2. A shared entry read "just now", and its notification showed the right time.
3. With "Use this device's time zone", days and times were Bangkok's.
4. Reworded, because Mike was in Bangkok. With the zone switched to America/Vancouver, between 07:00
   and 14:00 Bangkok time (17:00 to midnight in Vancouver, when the UTC day is already the next one),
   a task due on Vancouver's current date was not overdue.
5. Read on the live graph, read-only: the record `utc_instants_2026_10` is in state `applied` and
   carries the hash approved in the deploy sitting (`e095aab7…`). The manifest is still in
   `~/.local/state/skuel/utc_instants_2026_10/`, and the file's SHA-256 is that hash.
6. `DTZ` and SKUEL038 read 0. Both tiers passed whole on PR 9's head in a process on
   America/Vancouver and in one on Asia/Bangkok: 22,595 unit tests and 6,991 integration tests in
   each (#1959). `main`'s CI on `02f1f6ee0` is green.

## What the arc leaves

**What is true now.**

- A writer stamps an instant as aware UTC (`now_utc()`), and a stored value without an offset reads as
  UTC (`as_utc`). A process runs in its host's zone, and that zone decides nothing stored and nothing
  a page shows. The one door that can store a moment without its offset is the vault's, for the
  datetime fields of a file that are named as open below.
- A vault file's `created_at` or `completed_at`, a choice's `decision_deadline` and `decided_at`, and a
  habit's `started_at` and `last_completed`, given as a bare day or as a time with no offset, are read
  in the owner's zone and stored as one UTC text, a bare day as that day's first instant there. All but
  the first were ruled at the close (Mike, 2027-01-02) and built after it: `completed_at`, which an
  Event, a Choice and a Habit have, in #1961, and the other four in the change that followed. A file
  already ingested keeps its stored value until it is next ingested. No stored `completed_at` came from
  a vault file (the live graph, 2027-01-02), so none needed changing; the other four were not counted
  there.
- The stored corpus is UTC: 1,236 values were moved on 2026-09-28. `Neo4jConnection.connect` refuses a
  graph that holds data unless the migration's record is `applied`, so an older snapshot is refused
  rather than misread.
- "Today", "overdue", a habit's day, a report's week and every time a page shows are in the user's
  zone: the one chosen in Settings, else `SKUEL_TIMEZONE`. Changing it changes nothing stored.
- The activity-report cooldown and a share's age are right on any host.
- What holds it: ruff `DTZ` and SKUEL038 over every tree but `tests/` and `scripts/migrations/`;
  `tests/unit/test_cypher_instant_ordering.py`, which refuses a raw Cypher ordering of an instant; and
  tests of the cooldown, displayed times, today and overdue, and the day of an instant in processes
  off UTC ([§ Left by PR 9](#left-by-pr-9)).

**What was accepted, and why.**

- *An instant has two storage shapes,* and text stamps with and without an offset sit in one column:
  each writer keeps its shape, and one shape was not this arc (R5). So a Cypher ordering or comparison
  reads a stamp through `datetime()`; ordered as text, such a column can be wrong. The unit test that
  refuses a raw ordering sees neither a comparison nor an order key composed outside the `ORDER BY`
  text.
- *Rows the Docker app wrote in the sandbox era,* in a UTC process, with no server stamp beside them:
  nothing tells them from the laptop's, so any there are were moved with them and read seven hours off
  (R3).
- *Authored days stored as UTC midnight, one authored `+07:00` edge stamp, and stamps inside JSON that
  no code compares* were left as they were (R6). A file's authored-day `created_at` becomes that day's
  first instant in the vault's zone when the file is next ingested.
- *No prompt when a device's zone differs from the chosen one* (R2).
- *The migration is not undone.* `--revert` served the deploy sitting; the app has written since, so a
  fix goes forward.
- *Naive clocks in `tests/` and in the one-shot `scripts/migrations/`* are outside the two lint rules:
  the first are test data, the second record old patterns.
- *A script's console lines show the host's time,* with no offset. Nothing is stored from them.

**What is open, and where it lives.**

- **Nine datetime fields a file may name are still stored as written,** and one without an offset is
  read as UTC; their reading is not ruled. The app stamps or counts each of them itself, and a file has
  no need to name one: an event's `rescheduled_at`, a goal's `last_progress_update`, a life path's
  `designated_at` and `vision_captured_at`, and a path step's `last_applied_date`,
  `last_practiced_date`, `last_built_into_habit_date`, `last_reflected_date` and
  `last_choice_informed_date`. A path step's `_substance_cache_timestamp` is a tenth, which no author
  would write. Found by handing every datetime field of every file type to the door's own functions.
- **`POST /api/habits/track` reads a time without an offset as UTC,** where a request model's datetime
  field is read on the user's clock. No page calls the door; the calendar's sends a day. Recorded here
  only.
- **A goal's date stored as a moment would name two days.** The user context reads a stored start or
  target date with `day_named` (the moment's day in the user's zone), the mapper by its digits. The
  UserContext arc left the question to this one ([its record](usercontext-fields.md)), and it is not
  answered. The mapper stores a date field as its ISO day, so no door writes one in that shape.
- **The staged `get_behavioral_insights` reads `task.completed_at`,** which `Task` does not have: its
  PLANNED entry in `scripts/detect_bloat.py` holds the decision it waits on.
- **`list_steps_raw` orders by an expression its caller composes,** so a caller that passed an instant
  would order its text. Only `sequence` reaches it:
  [Field-Name Guarding in Cypher](../field-name-guarding-in-cypher.md).
