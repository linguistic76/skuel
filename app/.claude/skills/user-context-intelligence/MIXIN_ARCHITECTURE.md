# Mixin Architecture

`UserContextIntelligence` is composed from seven mixins (ADR-021) rather than inheriting
`BaseAnalyticsService`. A `BaseAnalyticsService` owns one domain's backend and analyses that
domain's entities; this class owns no backend and synthesises across domains from one user's
context.

```python
class UserContextIntelligence(
    LearningIntelligenceMixin,
    LifePathIntelligenceMixin,
    SynergyIntelligenceMixin,
    ScheduleIntelligenceMixin,
    TemporalMomentumMixin,
    DailyPlanningMixin,
    PerceptionIntelligenceMixin,
): ...
```

All files are in `core/services/user/intelligence/`.

---

## The Shared Base

Every mixin inherits `IntelligenceMixinBase` (`_base.py`). It carries annotations only — the
values are assigned in `UserContextIntelligence.__init__`.

```python
class IntelligenceMixinBase:
    context: RichUserContext

    tasks: TasksService
    goals: GoalsService
    habits: HabitsService
    events: EventsService
    choices: ChoicesService
    principles: PrinciplesService

    ku: KuService
    ps: PsService
    lp: UnifiedRelationshipService
    exercises: ExerciseOperations  # ExerciseService, as the services container holds it

    report: ReportRelationshipService
    calendar: CalendarService

    vector_search: Neo4jVectorSearchService | None
    zpd_service: ZPDOperations | None
    filtered_providers: dict[str, FilteredContextProvider]
```

The types are imported under `TYPE_CHECKING` only, so no mixin pays a runtime import fan, and
mypy checks every call a mixin body makes on `self.tasks`, `self.exercises`, … against the type
it names. `exercises` is the `ExerciseOperations` protocol because that is what the services
container holds; the two daily-plan methods the hub calls are on it.

A mixin declares no attributes of its own and defines no `__init__`. State lives on the
context.

---

## What Each Mixin Provides

This section gives each method's contract — what it reads, what it returns, and the behaviour
a caller can rely on or must not assume. It does not restate the scoring. Weights, thresholds
and branch order live in the method and change there; read the method before depending on a
number.

### LearningIntelligenceMixin — methods 1–4

| Method | Reads | Returns |
|--------|-------|---------|
| 1 `get_optimal_next_path_steps` | `zpd_service`, `vector_search`, `ps`, `ku`, `tasks`, context | `Result[list[PathStep]]`, at most `max_steps` |
| 2 `get_learning_path_critical_path` | context | `Result[list[str]]` — `[]` without a `life_path_uid` |
| 3 `get_knowledge_application_opportunities` | context | `Result[dict[str, list[str]]]` — six keys, never fails |
| 4 `get_unblocking_priority_order` | context | `Result[list[tuple[str, int]]]`, highest count first |

**Method 1 has four candidate sources, tried in this order:** the ZPD assessment (its learn
actions, else its proximal zone), vector search, `ps.get_ready_to_learn_for_user`, and the
context's own `get_ready_to_learn()`. Which one answers depends on what is wired and what each
returns. A source scores its own candidates and hands them to `_rank_steps`, where the two
flags act:

- **`consider_goals`** — each goal a step serves adds `NextStepRanking.GOAL_WEIGHT_PER_GOAL`
  to its `priority_score`, up to `GOAL_WEIGHT_MAX`; the weight lifts a score no higher than
  1.0, so a step a source already scored near the top gains less. Off, goal alignment changes
  no score and moves no step. `aligns_with_goals` and the rationale name the goals either way.
- **`consider_capacity`** — the returned steps fit `context.available_minutes_daily`
  together. Walking the ranking, a step is kept when its `estimated_time_minutes` fits in what
  is left of the day, so a step too long for the remainder is skipped and a shorter one ranked
  below it can be kept. Off, no step is dropped. Time changes no score in either case.

The steps come back in descending `priority_score` order; candidates that tie keep their
source's order.

What a caller must not assume:

- **What a built context gives the flags.** `consider_goals` weighs a step by every active goal
  that requires its Ku — `_find_aligned_goals` is `context.active_goals_requiring(ku_uid)`, a
  walk over `active_goal_uids` against `goal_knowledge_required`, with no `goal_type` test, so
  outcome and process goals count as much as learning ones. `learning_goals` (written from
  `goal_type`) shapes only the vector-search query text. A step's minutes come from
  `context.estimated_minutes(uid, 60)`:
  a path step the user has in progress answers with its own `estimated_time_minutes`, any other
  candidate the 60-minute default, so `consider_capacity` keeps at most
  `available_minutes_daily // 60` of those. The context source reads `ready_to_learn_uids`
  (unmastered, every prerequisite mastered), derived by the rich build.
- **The goal weight re-ranks the candidates a source returned.** A source hands over at most
  twice `max_steps` candidates, chosen by its own score; a goal-aligned step outside that cut
  is not weighed.
- **A failed application read fails the answer.** Steps from the first three sources are
  enriched by `_get_application_opportunities_for_ku`, which returns `Result`; a failed tasks,
  habits or events read propagates as `Result.fail`, never a raise. The reads take the uid the
  source handed over — a Ku uid (ZPD, vector) or a PathStep uid (`ps`) — and
  `PsApplicationDiscoveryService` matches it as an `:Entity` without verifying it first, so an
  unknown uid is an empty answer.
- **The vector source searches the Ku index** — `learning_aware_search(label="Ku", …)`
  (`LEARNING_STATE_LABELS`), because every hit becomes a step named by its uid as a Ku. The
  whole-corpus `Entity` index holds every user's tasks, goals and entries beside the curriculum
  and is not searched; a hit is a published Ku and nothing else.
- **A step's `title` is its Ku's published title on every source.** The vector and `ps` rows
  carry it; the ZPD and context sources hand over Ku uids alone, so their steps are built with
  the `Knowledge Unit {uid}` placeholder and named after the cut in one
  `ku.get_published_titles` read (`_with_titles`). A uid the read withholds — no such Ku, or one
  marked draft — keeps the placeholder; a failed read fails the answer.

How the assessment is computed belongs to the [zpd](../zpd/SKILL.md) skill.

**Method 3** returns six keys — `tasks`, `habits`, `goals`, `events`, `choices`, `principles` —
all from the context's links, so it reads no service and cannot fail: active tasks applying the
Ku; active goals requiring it; active habits applying it, then those supporting those goals;
upcoming events applying it, then those reinforcing those habits (`events_by_habit`) — none
cancelled, completed or already over; pending choices it informs; active principles grounded in it. Its door is
`/explore/ku/{uid}/apply`, "Where you can apply this" on the Ku reading page.

### LifePathIntelligenceMixin — method 7

`calculate_life_path_alignment()` reads the context and calls no service.

- Without `context.life_path_uid` it returns `Result.ok` with every score `0.0` and
  `alignment_level="undefined"`.
- With one, `alignment_level` is `flourishing`, `aligned`, `exploring` or `drifting`.
- With one, it always reaches a strict accessor, so it needs a rich context.
- Its Momentum is the average of a habit-streak factor, a workload factor and an at-risk-habit
  factor, or the average of those with the learning factor (0.2 for each Ku of
  `recently_mastered_uids`, capped at 1.0) when that is the larger: mastering knowledge never
  lowers it. The factors:
  [USER_CONTEXT_INTELLIGENCE.md § Method 7's Momentum](/docs/intelligence/USER_CONTEXT_INTELLIGENCE.md#method-7s-momentum).

This is not the substance figure `/lifepath/alignment` bands its steps by: that page's
step-level half (`lifepath_ui.py`), `analytics_summary_api.py` and the progress report call
`AnalyticsService.calculate_life_path_alignment(user_uid)`, a different implementation
returning a dict.

### SynergyIntelligenceMixin — method 6

`get_cross_domain_synergies(min_synergy_score=0.3, include_types=None)` runs one detector per
key in `include_types`, drops results under the minimum score, and sorts by score.
`include_types=None` runs all six.

| `include_types` key | `source_domain` → `target_domain` | `synergy_type` |
|---------------------|----------------------------------|----------------|
| `habit_goal` | `habit` → `goal` | `supports` |
| `task_habit` | `habit` → `task` | `builds` |
| `knowledge_task` | `knowledge` → `task` | `enables` |
| `principle_goal` | `principle` → `goal` | `informs` |
| `goal_learning` | `knowledge` → `goal` | `enables` |
| `engagement_completion` | `pathstep` → `multi` | `spawns` |

It reads the context and calls no service. Each detector has its own scoring and its own
skip conditions — `_detect_engagement_synergies`, for one, emits nothing for an abandoned
engagement or one that spawned nothing, and scores the rest by branch. Read the detector.

### ScheduleIntelligenceMixin — method 8

`get_schedule_aware_recommendations(max_recommendations=5, time_horizon_hours=8,
respect_energy=True)` returns `Result[list[ScheduleAwareRecommendation]]` — at most
`max_recommendations` long, highest `overall_score` first; each recommendation carries the
entity's title from the rich context (`rich_entity_titles`), or its uid when the context has none.

- It reads one service, the calendar, twice. `self.calendar.event_items_in_range` — the user's
  events in the horizon (every priority, not done), which take the minutes they overlap it, an
  overlap counted once. `self.calendar.habit_items_for_day` — the habits that recur today and
  are not done today (`pending_habit_uids`): the at-risk item and the daily item each take the
  first three of their candidates that are pending, and a user with no at-risk and no daily
  habit costs no habit read. A failed calendar read, either one, is the one error it answers
  with. Habits take no time in the horizon: they are candidates it recommends.
- The free minutes (`_calculate_available_minutes`) are the horizon less the events' minutes,
  capped at `context.available_minutes_daily`; each task and habit carries whether it fits them
  (`fits_available_time`). The workload score takes no minutes: at 0.9 or more it adds the
  `rest` recommendation, and above 0.7 the energy guess is "low". The score is what is left
  of today over the day's capacity (`UserContext.items_left_today`: the tasks due today or
  overdue, today's events not completed, the daily habits pending today), so a habit done
  today and an open task due later weigh nothing in it.
- It always reaches a strict accessor, so it needs a rich context.
- The time slot is a `TimeOfDay`: `context.preferred_time` when it is a stated slot, else the
  clock's hour through `TimeOfDay.from_hour` (`ANYTIME`, the default, means no preference). The
  scorer has a verdict for every slot — early morning, morning and afternoon lift a task (0.9),
  early morning and morning lift learning (0.95), late night lowers everything but a habit
  (0.5), the rest score the 0.7 default; a habit is 0.85 whatever the hour.
- A `rest` recommendation (`uid="rest"`, `entity_type="meta"`) may be in the list.

### TemporalMomentumMixin

Synchronous; no I/O.

```python
def compute_momentum_signals(self) -> MomentumSignals: ...
```

`MomentumSignals` is a TypedDict in `core/ports/query_types.py`. The keys are `velocities`,
`neglected`, `habit_consistency` and `phase`. `habit_consistency` is `float | None` — the mean
of `context.habit_completion_rates` (each active habit's adherence, derived at read time), `None`
when no active habit has a rate yet. `phase` is one of
`accelerating`, `steady`, `decelerating`, `unknown`; it is `unknown` only when
`context.entities_rich` is empty. `DailyPlanningMixin` turns the signals into warnings and a
rationale clause.

### DailyPlanningMixin — method 5

Covered in [SKILL.md](SKILL.md) § The Flagship. It is the only mixin that reads
`filtered_providers`, and it reaches `TemporalMomentumMixin`'s methods through the composed
class (declared for mypy under `TYPE_CHECKING`).

The two bucketing helpers, `_build_engaged_groups` and `_compute_available_to_start`, are
module-level functions in `daily_planning.py`.

### PerceptionIntelligenceMixin — method 9

`get_cross_domain_perception_analysis()` merges three sources of dual-track check-ins
(ADR-030-dual-track-assessment-pattern) into one rollup:

| Source | Read from |
|--------|-----------|
| Per-entity — Goals, Habits, Principles | each facade's backend read through `find_all_by(…, user_uid=...)` — the user's whole set per domain, up to `QueryLimit.MAXIMUM` with a warning at the cap — taking `dual_track_checkins[-1]` per entity |
| User-level — productivity, engagement, decision quality | `context.dual_track_checkins` |
| Knowledge — per-Ku mastery | `context.knowledge_checkins` |

A failed per-entity read is logged and counted as empty; the others still contribute. The result
is the `PerceptionAnalysis` TypedDict (`core/ports/query_types.py`): `per_domain`,
`over_rated_domains`, `under_rated_domains`, `accurate_domains`, `total_assessed_entities`,
`insights` and `has_data`.

No LLM. Its door is the `perception` Insights card, linked to `/self-checkin` — see
[SKILL.md](SKILL.md) § Who calls them.

---

## Adding a Mixin

1. Create the module beside `daily_planning.py`. Inherit `IntelligenceMixinBase`; declare
   nothing the base already declares.

   ```python
   class FocusIntelligenceMixin(IntelligenceMixinBase):
       """Deep-work recommendations from the context's schedule fields."""

       def get_deep_work_minutes(self) -> int:
           event_minutes = 60 * len(self.context.today_event_uids)
           return max(0, self.context.available_minutes_daily - event_minutes)
   ```

2. Add it to the bases of `UserContextIntelligence` in `core.py`.
3. Export it from `core/services/user/intelligence/__init__.py`.
4. If it needs a service the class does not hold, add the annotation to `IntelligenceMixinBase`,
   the parameter to `UserContextIntelligence.__init__`, the entry to the factory's
   `_required_services` and its `_HubServices` TypedDict, and the argument in `services_bootstrap/_intelligence_hub.py`.
5. A method with no `await` is `def`, not `async def` (SKUEL029). Methods 2, 4, 6, 7 and 8 are
   `async` without awaiting because a protocol or a facade delegation awaits them; each carries
   the lint suppression naming that reason.

---

## Testing a Mixin

Compose the mixins under test into a small class and give it a stub context — a dataclass with
the fields the method reads. `tests/unit/test_daily_planning_domain_stats.py` is the model:

```python
class MockDailyPlanningService(TemporalMomentumMixin, DailyPlanningMixin):
    def __init__(
        self,
        context: object,
        filtered_providers: dict[str, object] | None = None,
    ) -> None:
        self.context = cast("Any", context)  # boundary: stub stands in for RichUserContext
        no_op = make_no_op_service()
        self.tasks = self.habits = self.goals = no_op
        self.events = self.choices = self.principles = no_op
        self.ps = self.exercises = no_op
        self.vector_search = None
        self.filtered_providers = cast("Any", filtered_providers or {})  # boundary: mock providers
```

Guard each mocked method name against the real facade so a rename fails the test:

```python
_ = HabitsService.get_at_risk_habits_for_user
service = AsyncMock()
service.get_at_risk_habits_for_user = AsyncMock(return_value=Result.ok([]))
```

A planner or schedule under test that has a habit to offer also needs `self.calendar`: a stub
whose `habit_items_for_day` answers day-stamped `CalendarItem`s
(`tests/unit/test_habits_offered_when_due_and_not_done.py`). With no habit to offer the
calendar is not read for habits and the stub can be left out.

A provider mock returns a `ListContext`-shaped dict; the stats it carries are whatever the test
supplies, so a passing warning test says nothing about what the live facade's stats contain.

---

## Anti-Patterns

### Overriding a mixin method on the composed class

Put the change in the mixin that owns the method, or in a new mixin placed earlier in the bases.

### State on a mixin

```python
# WRONG
class CachingMixin(IntelligenceMixinBase):
    def __init__(self) -> None:
        self._cache: dict[str, int] = {}
```

`UserContextIntelligence.__init__` does not call `super().__init__()`, so a mixin's `__init__`
never runs.

### Re-declaring the shared attributes

Declaring `tasks` or `context` on a mixin creates a second declaration that can drift from
`IntelligenceMixinBase`. Inherit the base.
