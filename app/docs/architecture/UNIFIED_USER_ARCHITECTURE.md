---
title: User Architecture — User Model, Auth, Roles, and UserContext
updated: 2026-12-24
status: current
category: architecture
tags:
- architecture
- unified
- user
- mega-query
- authentication
- roles
related:
- ADR-015
- ADR-018
- ADR-022
- ADR-029
related_skills:
- user-context-intelligence
---
# User Architecture

SKUEL's user system has two distinct objects that serve different purposes:

| Object | Location | Purpose |
|--------|----------|---------|
| `User` | `core/models/user/user.py` | Frozen domain model — identity, preferences, role |
| `UserContext` | `core/services/user/unified_user_context.py` | Runtime state — everything a user has done |

`User` is what a user *is*. `UserContext` is what they *have* — all their entities, relationships, and graph neighbourhoods in one object, built by the MEGA-QUERY. `UserContext` carries core identity fields (`user_uid`, `username`, `display_name`, `email`, `user_role`) from the `User` model — only fetch `User` directly when you need `user.preferences` (the full `UserPreferences` object).

---
## Related Skills

For implementation guidance, see:
- [@user-context-intelligence](../../.claude/skills/user-context-intelligence/SKILL.md)

## The `User` Domain Model

**File:** `core/models/user/user.py`

```
User (frozen dataclass, inherits BaseEntity)
├── Identity:     email, display_name
├── Role:         role: UserRole  (REGISTERED / MEMBER / TEACHER / ADMIN)
├── Preferences:  preferences: UserPreferences
│   ├── learning_level, preferred_time_of_day, available_minutes_daily
│   └── energy_pattern: dict[TimeOfDay, EnergyLevel]
└── State:        active_entity_uids: set[str], interests: list[str]
```

Username is stored in the inherited `title` field from `BaseEntity`. Use `user.title`, not `user.username`.

**Role methods:**
```python
user.has_permission(UserRole.TEACHER)  # hierarchy-aware check
user.is_teacher()                      # TEACHER+
user.can_manage_users()                # ADMIN only
user.is_subscriber()                   # MEMBER+ (paid)
user.is_trial()                        # REGISTERED only
```

### Two Kinds of Model

```
Edge   user_request.py   Pydantic — API boundary validation
Core   user.py           Frozen domain model — this is the User; the Neo4j mapper reads and writes it
```

---

## Graph-Native Authentication

All auth state lives in Neo4j. No external auth service.

```
┌──────────────────────────────────────────────────────────┐
│                    GraphAuthService                       │
│   (core/auth/graph_auth.py)                              │
├──────────────────────────────────────────────────────────┤
│  sign_up()   → User node with bcrypt password_hash       │
│  sign_in()   → Verifies password, creates Session node   │
│  sign_out()  → Invalidates Session node                  │
│  validate()  → Checks Session validity                   │
└──────────────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────┐
│                     Neo4j Graph                          │
├──────────────────────────────────────────────────────────┤
│  (User)-[:HAS_SESSION]->(Session)                        │
│  (User)-[:HAD_AUTH_EVENT]->(AuthEvent)                   │
│  (User)-[:HAS_RESET_TOKEN]->(PasswordResetToken)         │
└──────────────────────────────────────────────────────────┘
```

**Key components:**

| Component | Location | Purpose |
|-----------|----------|---------|
| `GraphAuthService` | `core/auth/graph_auth.py` | Main auth service |
| `SessionBackend` | `adapters/persistence/neo4j/session_backend.py` | Neo4j session storage |
| `Session` | `core/models/auth/session.py` | Session frozen dataclass |
| `AuthEvent` | `core/models/auth/auth_event.py` | Audit trail |
| `PasswordResetToken` | `core/models/auth/password_reset_token.py` | Reset tokens (email or admin-generated) |

**Security:**
- Bcrypt password hashing stored in Neo4j
- 32-byte secure random session tokens with 30-day expiry
- 5 failed attempts → 15-minute lockout (tracked via graph queries)
- HTTP-only signed cookies
- Password reset via email (Resend) or admin-initiated, tokens valid 15 minutes

**Auth flows:**
```python
# Registration
await graph_auth.sign_up(email, password, username, display_name)
# → Creates (User) node with password_hash

# Login
result = await graph_auth.sign_in(email, password, ip_address, user_agent)
# → Creates (User)-[:HAS_SESSION]->(Session)
# → Returns { user_uid, session_token }
set_current_user(request, user_uid, session_token)

# Password reset (self-service via email)
await graph_auth.reset_password_email(email)  # sends Resend email

# Password reset (admin-initiated)
token = await graph_auth.admin_generate_reset_token(user_uid, admin_uid, ...)
await graph_auth.reset_password_with_token(token_value, new_password, ...)
```

**See:** [ADR-022: Graph-Native Authentication](../decisions/ADR-022-graph-native-authentication.md)

---

## User Roles

Four-tier system stored in `User.role` (Neo4j field):

| Role | Level | Key Permissions |
|------|-------|-----------------|
| `REGISTERED` | 0 | Free trial — unlimited curriculum + activities |
| `MEMBER` | 1 | Paid subscription — unlimited access |
| `TEACHER` | 2 | Member + reviews submitted work; curriculum is authored in the content vault (ADR-091) |
| `ADMIN` | 3 | Teacher + user management, password reset |

**Route protection:**
```python
get_user_service = make_service_getter(services.user)

@require_admin(get_user_service)
async def admin_only_route(request: Request, current_user: Any = None):
    ...
```

**See:** [ADR-018: User Roles](../decisions/ADR-018-user-roles-four-tier-system.md)

---

## UserContext — The User's Complete Runtime State

**The problem:** Understanding a user without `UserContext` requires 15+ separate queries across all domains. Stats are disconnected from UIDs. Intelligence services can't see across domain boundaries.

**The solution:** One object, built by one concurrent round-trip — the MEGA-QUERY plus the statements that run beside it — and consumed by all intelligence services. Stats are computed FROM UIDs — no duplication, no drift. Core identity fields (`user_uid`, `username`, `display_name`, `email`, `user_role`) are populated from the `User` model during context building — callers should use `UserContext` directly instead of fetching `User` separately (the builder already resolves the user internally).

```
Graph (Neo4j) → MEGA-QUERY (one statement per read family, merged) + its side statements → UserContext → UserContextIntelligence → Recommendations
                  ^                                                                          ^
       one concurrent round-trip                                                    "What should I work on?"
```

**Why the MEGA-QUERY is one statement per read family, not one statement:** a Cypher statement is served from the server's plan cache only up to a size — cumulative across `MATCH`es, `WITH`s and the `RETURN` map — past which the server re-plans it on *every* execution (~0.5 s self-hosted, ~1 s on AuraDB Free, against ~40 ms of actual execution), and the planner's cost is super-linear in statement size, so the cold first build on a server is set by the largest statement. `RICH_CONTEXT_STATEMENTS` (`user_context_queries.py`) is the registry: one statement per read family — tasks & goals (`progress_counts` spans both), habits & events (the practice pair; its events match reads every event the user owns and hands back one small row each — its day, its status and its recurrence pattern, from which the populator writes `completed_event_uids`, `missed_event_uids` and `recurring_event_uids` by the rule in `core/models/event/standing.py` — while the uid lists and the rich rows keep to the window; the standard build reads the same row in `CONSOLIDATED_QUERY`), habit adherence (each active habit's `:HabitCompletion` stamps in the trailing adherence window — the only statement that reads that label), principles & choices (the values pair the populator integrates; its choices match reads every choice the user owns, so the pending and the decided, `resolved_choice_uids`, are listed with no window, while the rich rows keep to the pending and the window's), principle support (what each active principle is linked to, every link unsliced: the goals it `SUPPORTS_GOAL`, the tasks `ALIGNED_WITH_PRINCIPLE`, the habits that embody it or that it inspires — `principle_supported_goals` for the principle→goal synergy, and the `principles_by_goal` / `principles_by_task` / `principles_by_habit` lookups the daily plan's principle slot and the relevance score read), principle choice outcomes (how the choices each owned principle informs turned out, every link unsliced and all time — `PrincipleChoiceOutcomes` per principle, the same tally `PrinciplesBackend.get_principle_choice_outcomes` reads for the principle page — and how many of the user's choices any owned principle informs: `principle_guided_choice_counts`, `principle_choice_satisfaction_avg`, `principle_integration_score` and its numerator `decisions_aligned_with_principles`), knowledge (every user→Ku edge), curriculum (enrolled paths, active steps, MOCs), learner state (life path, latest report, active insights — the family most likely to grow), life-path knowledge (the Kus the designated life path's steps compose — `life_path_knowledge_uids`, the set `get_life_path_gaps()`, method 2's candidates and method 7's knowledge score read — each Ku's prerequisites, started or not, `life_path_prerequisites`, the order method 2 follows — and the user's goals that `SERVES_LIFE_PATH` it, `life_path_goal_uids`, read through `get_life_path_goal_uids()`). Each carries only its own names through its `WITH` lists and returns the partial of the merged map it owns; `execute_mega_query` runs them concurrently and merges by top-level key. The learning-loop reads (`SUBMISSION_STATS_QUERY`, `ENTRY_KNOWLEDGE_APPLIED_QUERY`) run beside them with the current-path-step, mastered-path-step (`MASTERED_PATH_STEPS_QUERY` — a mastered step is neither IN_PROGRESS nor a Ku, so no family carries it), engagement and group reads, so the wall cost is the slowest statement. `tests/integration/test_user_context_plan_cache.py` derives its parametrization from the registry and pins every statement under the edge with the driver's `result_available_after` (a line or `OPTIONAL MATCH` count is the wrong guard; the edge is server-version dependent); `tests/integration/test_rich_context_statement_equivalence.py` pins what the merged map contains for a learner seeded in every section. **A new read is a new registry entry, never a section appended to an existing statement.** Measured in [../roadmap/done/mega-query-plan-cache-cliff.md](../roadmap/done/mega-query-plan-cache-cliff.md).

### Two Depths

| Depth | Method | Fields | When to use |
|-------|--------|--------|-------------|
| **Standard** | `build(user_uid)` | UIDs and stats; the eight `RICH_ONLY_FIELDS` stay `None` | API responses, ownership checks |
| **Rich** | `build_rich(user_uid, window="30d")` | The same fields plus the eight rich-only ones, `entities_rich`, the derived knowledge maps and the ZPD capstone | Intelligence, daily planning |

`window` controls how far back the six activity sections look (`"7d"`, `"14d"`, `"30d"`, `"90d"`, or a calendar period such as `"2026-W37"` / `"2026-09"`): an entity is admitted if it is open or touched since the window's start.

```python
is_rich(context)             # TypeGuard[RichUserContext] — False for UserContext, True for RichUserContext
```

### Rich-Only Fields — Two Mechanisms, Different Jobs

Eight fields on `UserContext` default to `None` at standard depth and are populated only by `build_rich()`:

```
tasks_by_goal, habits_by_goal, at_risk_habits, blocked_task_uids,
principle_guided_choice_counts, principle_choice_satisfaction_avg,
recent_principle_aligned_choices, principle_integration_score
```

These are listed on `RichUserContext.RICH_ONLY_FIELDS` — metadata about what the subclass narrows. Reading them at standard depth is a bug, not a degraded path — so the codebase applies **two independent mechanisms**:

| Mechanism | What it is | What it protects against |
|-----------|------------|--------------------------|
| **Compile-time guard** | `RichUserContext(UserContext)` — subclass that narrows the eight fields from `X \| None` to `X`. Consumers that require rich data type their `context: RichUserContext`. | Calling rich-requiring methods with a standard context. mypy rejects it before runtime. |
| **Uniform read path** | `get_X()` / `X_or_empty()` accessors on `UserContext`. `get_X()` raises `RichContextRequiredError` at standard depth; `X_or_empty()` returns an empty container. SKUEL018 (lint) forbids direct `.<rich_only_field>` reads outside accessor-definition files. | Runtime None-leaks and inconsistent read shapes across consumers. |

**They stack; they do not substitute.** Narrowing to `RichUserContext` does not license inlining `self.context.habits_by_goal` in place of `self.context.get_habits_by_goal()`. The reason is consistency: not every consumer is typed against `RichUserContext` (some take plain `UserContext` and branch on `is_rich()`), and SKUEL018 is name-based by design so the read path stays uniform across both. The accessor call is the single audit chokepoint if the rich/standard contract ever changes; the type is the static safety net.

```python
# Intelligence / planning service — rich is required
class SynergyIntelligenceMixin:
    context: RichUserContext  # compile-time guard: mypy rejects a standard context

    def _detect_habit_goal_synergies(self):
        habits_by_goal = self.context.get_habits_by_goal()  # uniform read path
        ...

# Consumer that tolerates either depth — branch, then accessor
if is_rich(context):
    habits_by_goal = context.get_habits_by_goal()
else:
    habits_by_goal = context.habits_by_goal_or_empty()
```

The strict accessors delegate through `_as_rich("operation_name")`, a private helper on `UserContext` that guards with `RichContextRequiredError` on standard-depth contexts and returns `self` narrowed to `RichUserContext`. This is a runtime backstop — with `RichUserContext`-typed code, it never raises in practice.

### When to Use UserContext vs Domain Services

```
Need user state data?
├─ Intelligence / planning (cached analysis)
│  → UserContext.build_rich() then pass context into service
│
├─ Real-time API endpoint (fresh data)
│  → ps_service.get_ready_to_learn_for_user(context)
│
└─ Cross-domain graph traversal
   → service.relationships.get_related_uids(...)
```

Two clear paths (ADR-029): **context methods** for cached intelligence analysis, **service methods** for fresh real-time API responses. No intermediate layers.

### UserContext Powers Intelligence

```
UserContext (state)                  UserContextIntelligence (synthesis)
├── active_task_uids            →    get_ready_to_work_on_today()
├── goal_progress               →    calculate_life_path_alignment()
├── habit_streaks               →    get_cross_domain_synergies()
├── knowledge_mastery           →    get_optimal_next_path_steps()
├── in_progress_knowledge_uids  →    include_learning boost in planning
├── active_path_step_uids       →    path steps user is actively studying
└── (the rest of the snapshot) →    get_schedule_aware_recommendations()
```

Domain intelligence services (`TasksIntelligenceService`, etc.) analyse single domains. `UserContextIntelligence` synthesises across all domains.

---

## UserContextBuilder — 4-Module Architecture

**Location:** `core/services/user/`

```
user_context_builder.py    (~331 lines)   Orchestration — build() vs build_rich()
user_context_queries.py    (~1600 lines)  RICH_CONTEXT_STATEMENTS (one per read family), SUBMISSION_STATS_QUERY, ENTRY_KNOWLEDGE_APPLIED_QUERY, CONSOLIDATED_QUERY + the executor
user_context_extractor.py  (~351 lines)   Result parsing + relationship extraction
user_context_populator.py  (~235 lines)   Context field population
```

**Primary API:**
```python
class UserContextBuilder:
    async def build(self, user_uid: UserUID) -> Result[UserContext]:
        """Standard context — UIDs only. Requires user_service wired."""

    async def build_rich(
        self,
        user_uid: UserUID,
        min_confidence: float = 0.7,
        window: str = "30d",
    ) -> Result[UserContext]:
        """Rich context — UIDs + entities + graph neighbourhoods. Requires user_service wired."""
```

**`user_service` wiring:** `build()` and `build_rich()` resolve the `User` internally via `_resolve_user()`, which requires `user_service` to be set. `UserService.__init__` wires `user_service=self` automatically.

**ONE builder in production:** the builder `UserService.__init__` constructs is THE single app-wide instance — `services_bootstrap/compose.py` reuses `user_service.context_builder` for every consumer, and `_intelligence_hub` post-wires `zpd_service` + `ps_engagement_service` onto it. Never construct a second builder in production: a compose-level duplicate once received the ZPD/engagement post-wiring while `UserService.get_rich_unified_context` (the daily-plan path) kept using the internal one — `zpd_assessment` was silently None in production. Guarded by `tests/unit/services/test_user_context_builder_wiring.py` (including a source-level check that compose.py constructs no builder).

**Queries:**
```python
class UserContextQueryExecutor:
    async def execute_mega_query(self, user_uid, min_confidence) -> Result[dict]:
        """The MEGA-QUERY: one plan-cached statement per read family
        (RICH_CONTEXT_STATEMENTS), merged into one map."""

    async def fetch_current_path_steps(self, user_uid) -> Result[list[CurrentPathStepItem]]:
        """Path steps the user is actively studying (IN_PROGRESS), each with when it was
        put in progress and the learning paths holding it."""

    async def execute_consolidated_query(self, user_uid) -> Result[dict]:
        """Optimised standard context (UIDs only)."""
```

**Population methods** (`UserContextPopulator`):

`habit_completion_rates` is derived, never read off a node: both paths' statements project each
active habit's `:HabitCompletion` stamps in the trailing 30-day window (`HABIT_ADHERENCE_QUERY` on
the rich path, `CONSOLIDATED_QUERY`'s `habit_data` on the standard one, one Cypher fragment in
`query/cypher/habit_fragments.py`), and the populator turns each habit's completion days into its adherence
with `core/models/habit/adherence.py::habit_adherence` — completions over what the habit's
frequency expects in the window, cut short at the habit's start (`inception_day`: `started_at`, else `created_at`) and its schedule's end
(`recurrence_end_date`), at most 1.0. The rich path's `at_risk_habits` is judged from the same
rows (`habit_at_risk`: they also carry status and `last_completed`). A habit with
no rate (quarterly, yearly, one-time, or nothing due yet) is left out of the map, so it is never
averaged, and the at-risk rule judges it on lateness alone. A section missing those rows raises;
it is never read as 0.0. The same number is what a `Habit` read through `HabitsService` carries as
its derived `success_rate`. Design: `/docs/roadmap/habit-completion-persistence-bundle.md`.

The same rows sort the active habits at both depths (`populate_habit_kinds`): `daily_habits`
holds those recurring daily, on weekdays or on weekends, `weekly_habits` those recurring weekly
or every two weeks, and `keystone_habits` those marked as an identity habit (the row's
`is_identity_habit`). A habit of another recurrence, or of none, is in neither cadence list.
Each list keeps the order of `active_habit_uids`. From the same rows the sort writes
`pending_daily_habits`: the habits of `daily_habits` that recur today in the user's zone and
hold no completion today, by the calendar's own day test (`recurs_on`,
`core/models/habit/occurrence.py`, which `CalendarService` projects its chips through). The
workload score counts `pending_daily_habits`. The daily plan and the schedule-aware
recommendations read `daily_habits` as candidates and offer the habits in it that are pending
today ([USER_CONTEXT_INTELLIGENCE.md](../intelligence/USER_CONTEXT_INTELLIGENCE.md)).

Goal pace is derived the same way, at both depths (`populate_goal_pace`). Both statements return
one row per goal the user owns (`GoalPaceRow`: its progress as a fraction, its stored start date
and target date), never a verdict, because the verdict changes with the day it is asked on.
`goal_deadlines` holds each active goal's target date; a goal with none is absent.
`at_risk_goals` holds the active goals with a target date whose progress is under the share of
their time already used, or whose date has passed, as of today in the user's zone. The rule is
`core/models/goal/pace.py` (`share_of_time_used`, `behind_pace`, `goal_at_risk`): a goal with no
start date has used none of its time, a goal whose two dates are the same day has used all of
it, and on the target day the date has not passed. Progress and share are compared as
fractions, and two figures that float rounding alone parts are one figure (`SAME_FIGURE`), so a
goal exactly on its pace is not behind it; a progress that is not a finite number is no
progress. `Goal.is_on_track()` and `Goal.expected_progress_percentage()` read the same
functions, so the Goals page, the sidebar's Goals dot and the daily plan's goal slot answer by
one rule; the two goal risk lists (`GET /goals/risk-assessment`,
`GET /goals/predict-success`, and the completion forecast) name a goal behind by the same
verdict. Both lists keep the order of `active_goal_uids`.

Two task fields are read beside them. `this_week_task_uids` is collected by both statements:
the tasks due from Monday to Sunday of the week today is in, in the user's zone
(`today_and_week_params`), by due date alone, as `today_task_uids` is: a completed or cancelled
task is in both lists, and a reader that wants open work checks `active_task_uids`.
`task_priorities` is the rich build's (`populate_entities_rich`): each open task's `priority` as
a number, through `score_priority_level` (HIGH 1.0, MEDIUM 0.5, LOW 0.25, and 0.5 for a task that
states none). It is empty on a standard context.

**Mastered and in progress are the edge, at both depths.** `mastered_knowledge_uids` holds the Kus
the user holds a `MASTERED` edge to; `in_progress_knowledge_uids` holds the Kus the user holds an
`IN_PROGRESS` edge to and no `MASTERED` edge, so the two sets share no Ku (a Ku holding both edges
is mastered, and only mastered). The one definition is `core/models/pathways/knowledge_standing.py`;
both statements project each knowledge row with its edge's name, and both populators call it. The
score says how well, never whether: `knowledge_mastery` holds each Ku's score (at rich depth the
Kus of either set, a both-edge Ku by its `MASTERED` edge; at standard depth the mastered Kus), and
`mastery_timestamps` and `mastery_confidence_scores` stand beside it on the rich context. A reader
that asks whether reads the two sets; a reader that asks how well (the average, the review list,
the life-path knowledge score) reads the map.

The builder's last step (`UserContextBuilder._finalize_context`, called by both builds) derives
the workload score and, beside it, two flags. The score counts what is left of today
(`UserContext.items_left_today`, the one count): the tasks due today that are still open and
the overdue ones, today's events that are not marked completed, and the daily habits pending
today. A task due later is not counted, however many are open; an event whose time has passed
unmarked is. The count is divided by the day's capacity (`available_minutes_daily // 15`,
never less than one item) and capped at 1.0. `is_overwhelmed` is true when the score is at its
cap, 1.0, at both depths. `is_blocked` is true when `blocked_knowledge_uids` is not empty: a Ku
the user has not mastered has a prerequisite the user has not mastered
(`UserContext.unmet_prerequisites_by_ku` holds the rule; a mastered Ku is never blocked, whatever
its prerequisites). The property reads `ku_prerequisites`, which the rich build alone writes, so
the flag is `False` on a standard context whatever the graph holds. A flag set by hand on a
context is overwritten by the build. The score counts items against the day; it takes no minutes
from the time the schedule-aware recommendations offer, which is what the calendar's events leave
of the day
([USER_CONTEXT_INTELLIGENCE.md](../intelligence/USER_CONTEXT_INTELLIGENCE.md)).

| Method | What it populates | Path |
|--------|-------------------|------|
| `populate_standard_fields()` | `active_task_uids`, `active_goal_uids`, `habit_streaks`, `habit_completion_rates`, `in_progress_knowledge_uids`, etc. | Both |
| `populate_entities_rich()` | `entities_rich` dict (9 keys), the goal kinds, `principle_priorities`, `task_priorities` | Rich only |
| `populate_goal_pace()` | `goal_deadlines`, `at_risk_goals` | Both |
| `populate_user_preferences()` | `learning_level`, `preferred_time`, `available_minutes_daily` — from the parsed `User.preferences` model (the :User node stores a JSON-string blob, not flat preference properties) | Both |
| `populate_life_path()` | `life_path_uid`, `life_path_alignment_score` | Both |
| `populate_life_path_knowledge()` | `life_path_knowledge_uids`, `life_path_prerequisites`, `life_path_goal_uids` | Rich only |
| `populate_progress_metrics()` | `overall_progress` | Both |
| `populate_derived_fields()` | `tasks_by_goal`, `at_risk_habits` (`habit_at_risk`: an active habit overdue for its cadence, or with adherence under 0.5 on at least three due completions), `blocked_task_uids` | Rich only |
| `populate_activity_report()` | `latest_activity_report_*` fields | Both |
| `populate_submission_stats()` | `total_submission_count`, `pending_feedback_count`, `unsubmitted_exercises`, `pending_revised_exercises`, etc. (11 fields) | Rich only |
| `populate_cross_domain_insights()` | `cross_domain_insights` | Rich only |

---

## MEGA-QUERY Architecture

The MEGA-QUERY in `user_context_queries.py` fetches UIDs and full entity data with graph neighbourhoods in one concurrent round-trip: the `RICH_CONTEXT_STATEMENTS`, run together and merged (see *Why the MEGA-QUERY is one statement per read family* above).

`build_rich()` passes the activity window (`$window_start`) to every statement; the six activity sections admit an entity if it is open or touched since the window's start, and populate `context.entities_rich`.

### `entities_rich` — The Unified Rich Field

`entities_rich: EntitiesRich` — populated by `build_rich()`. All entries share the shape `{entity: <the node's model>, graph_context: {...}}`: `RichEntityItem[T]` in `core/ports/query_types.py`, where `EntitiesRich` names each key's model, so `context.entities_rich.get("tasks", [])` is a list of `RichEntityItem[Task]` and its readers read `item["entity"].status`, an `EntityStatus`, and `item["entity"].due_date`, a `date`. The executor reads every node the statements return as its model, once, through the persistence mapper (`read_rich_context_nodes`, `adapters/persistence/neo4j/rich_context_reader.py`, ADR-092); `core/` never receives a node's property map. A statement returns a node whole as every property but its vector (`n {.*, embedding: null}`): the vector is node state no model holds, and an embedded node's is 1,024 floats, about 9 KB on the wire. `tests/unit/test_rich_context_statement_merge.py` fails on a node returned with it. `graph_context` holds the `{uid, title, …}` rows the statement chose, not nodes.

| Key | Contents |
|-----|----------|
| `"tasks"`, `"goals"`, `"habits"`, `"events"`, `"choices"`, `"principles"` | 6 Activity Domains — active always included, completed included if touched within `window` |
| `"learning_paths"` | LP entities (normalised from `paths_rich`) |
| `"path_steps"` | PS entities (normalised from `steps_rich`) |
| `"ku"` | Window-engaged KUs only (mastered or viewed within window), each a Ku the knowledge statement read (a viewed node with no knowledge row, such as a viewed path step, is no Ku item); `graph_context.interaction_type` = `"mastered"` or `"viewed"` |

**A node the mapper refuses is in no list** — a stored `entity_type` that names another kind among them. So is a node whose uid is empty. The context still builds; the node is named once in `context.unread_rich_nodes` (`UnreadRichNode`: its kind, uid, title, the refusal's words and its place in the statement's list), its refusal logged at ERROR. The tasks and goals planners skip an active uid named there (any other active uid missing from its list still fails the call), the principles planner passes over an unread principle, the Askesis step choice puts an unread step back at its place and names it to the learner when it ranks ahead of the step chosen, and the admin activity snapshot lists the unread nodes of the domains it covers (`unread_nodes`). No other door shows it. Its row's neighbourhood is not read either: a refused task's dependencies are not in `task_dependencies`, so no blocked count, health figure or tasks badge counts it (`tests/integration/test_rich_context_holds_models.py`).

**A `graph_context` sub-collection is EMPTY when the entity has no neighbours** — never a one-element list of a null-filled map. That guarantee is load-bearing: `len(graph_context["guided_choices"])` is a legitimate way to count neighbours, and consumers do.

It is not free, because Cypher makes the wrong thing the default. `collect()` drops null *values*, but a **map literal is never null** — only its fields are — so `collect({uid: x.uid, …})` over an OPTIONAL MATCH that found nothing yields `[{uid: null, …}]`. Every map-collecting projection in the rich-context statements / `CONSOLIDATED_QUERY` is therefore written guarded (the shape exists elsewhere in the adapter layer and is not swept — see the test module's scope note):

```cypher
collect(DISTINCT CASE WHEN x IS NOT NULL THEN {uid: x.uid, title: x.title} END) AS …
```

`collect(x)`, `collect(x.uid)` and `collect(CASE WHEN … END)` need no guard — measured: all three yield `[]`. A new sub-collection that collects a bare map literal is rejected by `tests/unit/test_mega_query_null_placeholders.py`, and the runtime consequence is pinned on a real graph by `tests/integration/test_mega_query_empty_neighbours.py`.

`enrolled_paths_rich: list[RichLearningPathItem]` (`path`: a `LearningPath`), `active_path_steps_rich: list[RichPathStepItem]` (`step`: a `PathStep`), and `knowledge_units_rich: dict[str, RichKnowledgeUnitItem]` (`ku`: a `Ku`) are typed with their own TypedDicts. `entities_rich["learning_paths"]` and `entities_rich["path_steps"]` hold the same model objects as the first two.

### ActivityReport Fields — Both Paths

Both CONSOLIDATED_QUERY (standard) and MEGA-QUERY (rich) fetch the latest `ActivityReport` the user owns **that is their own generation** — an admin-written (`processor_type = 'human'`) report is the user's too (Submit & Share arc R11) but a review, not a generation, so both statements exclude it, null-safe — and populate the same fields:

| UserContext Field | What |
|-----------------|------|
| `latest_activity_report_uid` | UID of the most recent generated report |
| `latest_activity_report_period` | `"7d"` / `"14d"` / `"30d"` / `"90d"` |
| `latest_activity_report_generated_at` | When it was generated |
| `latest_activity_report_content` | The AI synthesis (never an admin's text) |
| `latest_activity_report_user_annotation` | User's own annotation (feeds next LLM prompt) |

`latest_activity_report_user_annotation` feeds the next report's LLM prompt via `_fetch_previous_annotation()`. (Its pre-ADR-082 keyword-triggered inclusion in Askesis's `build_llm_context()` was removed with the intent-selected dump — the Askesis prompt now grounds through the `ASKESIS_GROUNDING_FIELDS` projection.)

### Submission & Feedback Stats — Rich Path Only

`SUBMISSION_STATS_QUERY`, run beside the MEGA-QUERY, populates 11 submission/feedback tracking fields via `populate_submission_stats()`:

| UserContext Field | What |
|-----------------|------|
| `total_submission_count` | Cumulative student submissions |
| `submissions_in_window` | Submissions within activity window |
| `last_submission_date` | Most recent submission timestamp |
| `feedback_received_count` | Total feedback responses received |
| `feedback_in_window` | Feedback received within activity window |
| `pending_feedback_count` | Submissions still awaiting feedback |
| `assigned_exercise_count` | Exercises assigned via Group membership — always 0: it matches a scope ADR-091 retired ([case file](../roadmap/assigned-exercises-after-adr-091.md)) |
| `completed_exercise_count` | Assigned exercises with submissions — always 0, as above |
| `unsubmitted_exercises` | Up to 5 pending exercises (uid, title, due_date), due_date ASC — always empty, as above |
| `pending_revised_exercises` | Up to 5 pending revisions (uid, title, instructions, revision_number, ...), newest first (`created_at` DESC, a tie broken by `uid` DESC) before the cut at five. A revision is pending while it is still to do under the one rule `build_revision_state` (the rule the `/search` card and the review queue's Waiting view read): not turned in by the student — against it (`FULFILLS_REVISED_EXERCISE`, or `FULFILLS_EXERCISE` on a revision whose original is gone) or as a later version of the revision's exercise handed in after it was sent, whatever reviewer that asks — and not closed by the approval of the entry it answers (the revision's own stamp, `answer_approved_at`; no arm reads that entry, ADR-040 § A Revision Outlives the Entry It Answers) |

These fields are separate from `entities_rich` — they are scalar/list fields on `UserContext`, similar to `latest_activity_report_*` fields. `DailyPlanningMixin` reads `context.pending_revised_exercises` at Priority 2.3 (teacher revision feedback to address) and `context.unsubmitted_exercises` at Priority 2.5 (assigned exercises — empty since ADR-091, so the slot fills nothing; `/docs/roadmap/assigned-exercises-after-adr-091.md`).

### Caching

`UserContextCache` (`core/services/user/user_context_cache.py`) caches `UserContext` with a 5-minute TTL. `ProfileHubData` (`core/services/user_stats_types.py`) is a frozen, serialisable view computed FROM `UserContext` — stats derived from UIDs, not queried separately.

Two access modes on the facade: `UserService.get_rich_unified_context()` is cached-or-build (pays the MEGA-QUERY on a miss); `UserService.peek_cached_context()` is cache-hit-only and NEVER builds — for latency-sensitive surfaces that enrich opportunistically when a context happens to be warm (the `/search` capacity-warnings path, SEARCH_ARCHITECTURE § Personalization).

---

## Consuming UserContext Correctly

**Always accept `UserContext` as a parameter — never re-query user state inside a service.**

```python
# ✅ CORRECT
async def get_advancing_goals(self, context: RichUserContext) -> Result[list[ContextualGoal]]:
    goals = [item["entity"] for item in context.entities_rich.get("goals", [])]  # Goal models
    ...

# ❌ WRONG — duplicates what MEGA-QUERY already provides
async def get_advancing_goals(self, user_uid: UserUID) -> Result[list[ContextualGoal]]:
    goals = await self.goals_service.get_user_goals(user_uid)  # unnecessary query
    ...
```

**Orchestration layer builds context once:**
```python
context = await context_builder.build_rich(user_uid)  # one concurrent round-trip
result = await service.some_method(context)            # zero re-queries
```

### UserContext as Single Source of Truth

Services that need a user-state parameter take `UserContext` directly:

```python
async def get_ready_to_work_on_today(self, context: UserContext) -> Result[DailyWorkPlan]:
    ...
```

There is no parallel layer of ISP "awareness slice" protocols. `UserContext` is the contract.

**Why not narrower protocols.** An earlier design ([ADR-060](../decisions/ADR-060-userctx-single-source-of-truth.md)) defined 11 awareness protocols — `TaskAwareness`, `KnowledgeAwareness`, `CrossDomainAwareness`, `FullAwareness`, etc. — so callees could declare a minimum dependency surface. In practice the protocols re-declared ~25 fields that already lived on `UserContext`, creating two sources of truth that drifted by hand. Adding a field to `UserContext` did not widen the protocol surface, and the MyPy-enforced "this service only reads task state" guarantee was theoretical — anyone needing a new field could just widen the slice. The two-file maintenance burden outweighed the type-level minimization benefit, so the slices were collapsed into `UserContext`.

**What this means in practice.**
- A service taking `UserContext` can in principle reach into any of its fields. Trust the function's docstring (or its body) for what it actually reads — not the parameter type.
- Don't reintroduce slice protocols. If a service needs only one field, take that field as a primitive parameter instead of a wrapping protocol.
- Adding a new context field is a one-file change: `unified_user_context.py`.

**Cross-cutting depth and data:**
- `RichUserContext` vs `UserContext` — richness is determined by subtype membership (`isinstance(ctx, RichUserContext)`). Of the production builders, only `build_rich()` returns a `RichUserContext`; `build()` returns a plain `UserContext`. The runtime guards `is_rich()` (`TypeGuard[RichUserContext]`) and `_as_rich()` (raises `RichContextRequiredError`) both test `isinstance(..., RichUserContext)`; no planning method checks a flag. The hub (`UserContextIntelligence`, `context: RichUserContext`) and the two planning entry points that need rich data (`TasksPlanningService.get_actionable_tasks_for_user`, `GoalsPlanningService.get_advancing_goals_for_user`) take `RichUserContext` in their signatures, so a standard context is a type error there; the other planning methods (Habits, Principles, the rest of Tasks and Goals) are typed `UserContext` and read `entities_rich`, which a standard context leaves empty.
- `entities_rich[domain]` — planning services read the rich entity lists directly (`context.entities_rich.get("tasks", [])`); `entities_rich` is not a SKUEL018 rich-only field, so direct reads are the canonical path.

**Testing.** `UserContext` and `RichUserContext` are mutable `@dataclass` types (see Mutation Rules below) with `default_factory` defaults on almost every field, so a minimal fixture is one line:

```python
ctx = UserContext(user_uid="user_2b8e4d0a6c1f9573", username="alice")
ctx_with_tasks = RichUserContext(
    user_uid="user_2b8e4d0a6c1f9573",
    username="alice",
    active_task_uids=["task_abc"],
    overdue_task_uids=["task_xyz"],
    entities_rich={
        "tasks": [
            {"entity": Task(uid="task_abc", title="Fix bug", user_uid="user_2b8e4d0a6c1f9573"),
             "graph_context": {}}
        ]
    },
)
```

No slice-conforming stubs needed.

### Mutation Rules

`UserContext` is a read-only aggregate. Mutations happen via domain services.

| Field type | Mutable in context? |
|-----------|---------------------|
| Cache-local derived values (alignment score, workload) | Yes |
| Domain state (UIDs, progress) | **No** — go through domain service |
| Graph-sourced data (dependencies, blockers) | **No** — go through domain service |

---

## Key Files Reference

| Purpose | File |
|---------|------|
| User domain model | `core/models/user/user.py` |
| User Pydantic schemas | `core/models/user/user_request.py` |
| Graph auth service | `core/auth/graph_auth.py` |
| Session backend | `adapters/persistence/neo4j/session_backend.py` |
| UserContext class | `core/services/user/unified_user_context.py` |
| Context builder | `core/services/user/user_context_builder.py` |
| MEGA-QUERY | `adapters/persistence/neo4j/user_context_queries.py` |
| Extractor | `core/services/user/user_context_extractor.py` |
| Populator | `core/services/user/user_context_populator.py` |
| Context cache | `core/services/user/user_context_cache.py` |
| ProfileHubData + DomainStats | `core/services/user_stats_types.py` |
| Intelligence factory | `core/services/user/intelligence/factory.py` |
| UserContextIntelligence | `core/services/user/intelligence/core.py` |

---

## See Also

| Document | What it covers |
|----------|---------------|
| [ADR-015](../decisions/ADR-015-mega-query-rich-queries-completion.md) | MEGA-QUERY architecture decision |
| [ADR-016](../decisions/ADR-016-context-builder-decomposition.md) | Context builder 4-module decomposition |
| [ADR-018](../decisions/ADR-018-user-roles-four-tier-system.md) | Four-tier role system |
| [ADR-022](../decisions/ADR-022-graph-native-authentication.md) | Graph-native authentication |
| [ADR-029](../decisions/ADR-029-graphnative-service-removal.md) | Two-path rule (context vs service) |
| [USER_CONTEXT_INTELLIGENCE.md](../intelligence/USER_CONTEXT_INTELLIGENCE.md) | Intelligence methods, flagship API, daily planning |
| [AUTH_PATTERNS.md](../patterns/AUTH_PATTERNS.md) | Route auth patterns, `require_authenticated_user` |
| `.claude/skills/user-context-intelligence/SKILL.md` | Implementation guidance |
