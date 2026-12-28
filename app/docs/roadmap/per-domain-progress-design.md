---
title: "Per-Domain Progress Design"
updated: 2026-12-28
status: "staged — eleven UserContext fields wait on one design; ten have no writer, and their readers show the default to every user"
registered: "2026-12-22 (UserContext fields arc, row 0)"
ruled: "2026-12-22 — Mike: per-domain progress, velocity and time are 'designed or staged to be designed in the future'; a page that shows a writer-less field's default keeps showing it"
trigger: "the design session that answers § The question the design answers"
check: "grep -rn -E '(domain_progress|velocity_by_domain|time_invested_hours_by_domain|principle_alignment_by_domain|learning_velocity_by_domain|consistency_by_domain|acceleration_by_domain) =' core/services/user/ — a hit is a writer"
---

# Per-Domain Progress Design

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

`UserContext` (`core/services/user/unified_user_context.py`) declares eleven fields for a user's
progress, pace, consistency and time, most of them one figure per `Domain`. Nothing computes a
per-domain figure. Ten of the eleven have no writer, so every context holds their default, and
five of those ten are read by production code. Each carries a `# STAGED:` comment naming this
file. The arc that marked them is [UserContext's Fields — Ledger](done/usercontext-fields.md); the
other staged fields are in [Staged Context Fields](staged-context-fields.md).

## The eleven fields

"Declared to mean" is what the field's name, type and comment say. No ruling has given any of them
a definition.

| Field | Type | Declared to mean | Written |
|---|---|---|---|
| `overall_progress` | `float` | one progress figure for the user | yes, by the rich build: completed tasks over all tasks |
| `domain_progress` | `dict[Domain, float]` | progress per domain | no |
| `velocity_by_domain` | `dict[Domain, float]` | the rate of improvement per domain | no |
| `acceleration_by_domain` | `dict[Domain, float]` | whether that rate is increasing | no |
| `overall_consistency_score` | `float` | one consistency figure for the user | no |
| `consistency_by_domain` | `dict[Domain, float]` | consistency per domain | no |
| `time_invested_hours_by_domain` | `dict[Domain, float]` | hours invested per domain | no |
| `time_invested_this_week` | `float` | time invested in the current week | no |
| `time_invested_this_month` | `float` | time invested in the current month | no |
| `learning_velocity_by_domain` | `dict[Domain, float]` | the pace of learning per domain | no |
| `principle_alignment_by_domain` | `dict[Domain, float]` | how well a domain's activity agrees with the user's principles | no |

`overall_progress` is the one with a writer and has no reader. Its figure counts tasks alone: on
the live graph of 2026-12-22 it read 0.99 for one user and 0.0 for the other two.

## What the readers show today

Each reader below gets the default for every user. Mike's ruling of 2026-12-22 is that a page
showing such a default keeps showing it, as a marker of work to be done.

| Field | Reader | What every user gets |
|---|---|---|
| `domain_progress` | `calculate_domain_balance` (`core/services/askesis/state_scoring.py`), read by the Askesis user-state analysis as the health figure "balance" | 0.5, the function's answer for no data |
| `velocity_by_domain` | the Insights header's velocity line (`ui/patterns/personal_header.py`) | the label "Steady": the sum is 0 |
| `time_invested_hours_by_domain` | the same line | "0.0h invested" |
| `time_invested_hours_by_domain` | the profile-hub stats (`ProfileHubData`, `core/services/user_stats_types.py`, `total_learning_time_hours`) | nothing: no route reaches these stats (below) |
| `learning_velocity_by_domain` | `UserContext.calculate_learning_velocity()`, which five call sites read (below) | 0.0 |
| `principle_alignment_by_domain` | the life-path principle score (`core/services/user/intelligence/life_path_intelligence.py`), 30% of it | the neutral 0.15 of a possible 0.30 |
| `principle_alignment_by_domain` | the profile-hub stats (`avg_alignment`) | nothing: no route reaches these stats |

The profile-hub stats are built by `UserStatsAggregator.get_profile_hub_data`, which no route
calls; whether that stack gets a door or is deleted is an open ruling
([Tasks+ / One-Chrome Follow-ons](tasks-plus-follow-ons.md), the doorless-surfaces census). Its two
reads above would compute 0 hours and 0.0.

`calculate_learning_velocity()` is read at five places, all in Askesis:

| Where | What it does with 0.0 |
|---|---|
| `calculate_momentum` (`core/services/askesis/state_scoring.py`) | one of up to three factors averaged into the momentum score, always 0.0, so it lowers the average |
| the user-state health figure "momentum" (`core/services/askesis/user_state_analyzer.py`) | 0.0 |
| the user-state knowledge summary, `learning_velocity` (same file) | 0.0 |
| the risk assessment (same file) | the test is "below 0.2", so `stagnation_risk` is 0.8 on every user's analysis; no production code reads that key by name |
| the pattern insight "Accelerating learning pace" (same file) | the test is "above 0.7", so the insight is never produced |

Five fields have neither a writer nor a production reader: `acceleration_by_domain`,
`overall_consistency_score`, `consistency_by_domain`, `time_invested_this_week` and
`time_invested_this_month`. Tests construct a context with some of them and read the value back.

## The question the design answers

What progress, velocity, consistency and time invested mean per `Domain`, and from which stored
facts each is computed.

Before a writer can be built the design says:

1. **Which `Domain`.** The enum has two kinds of member: the kind of a thing (`tasks`, `habits`,
   `goals`, `knowledge`) and a subject area (`tech`, `health`, `personal`). An entity stores a
   subject area in its optional `domain` field, and its kind comes from its type. The tests that
   build these maps key them by subject area. The design picks one, or says the maps are two
   families.
2. **Progress of what.** A goal stores progress. A task is open or completed. A habit has a streak
   and an adherence rate. Knowledge has mastery. What one figure per domain adds up, and whether
   `overall_progress` stays the share of tasks completed.
3. **Velocity over what window, from which timestamps.** A rate needs two readings. The graph
   stores when a task was completed, when a Ku was mastered and when a habit was done; it stores
   no earlier value of a progress figure.
4. **Time from which record.** A task stores `actual_minutes`; an event and a habit store an
   expected `duration_minutes`; a Ku view stores seconds spent. Nothing stores time spent on a
   goal, a choice or a principle.
5. **Alignment with principles per domain.** The stored facts are a principle's links to goals,
   tasks, habits and choices. The life-path score already has a component built on the choices a
   principle informs; the design says what a per-domain figure adds to it.
6. **Each reader's rule.** The five places that read the learning velocity compare it with fixed
   numbers (0.2, 0.7, a cap of 1.0). The design sets the scale the writer produces, and the
   readers' numbers with it.
7. **Depth and cost.** Which fields a standard context carries, and whether the figures are a new
   statement in the rich build's registry or keys on rows already read.

The design may also rule a field unnecessary. Until it does, nothing here is deleted.

## Beside this design

`progress_counts` in the tasks-and-goals statement feeds only `overall_progress`, and its two goal
counts feed nothing. The statement's comment gives `progress_counts` as the reason tasks and goals
are read in one statement. If the design moves or drops `overall_progress`, that reason goes with
it.
