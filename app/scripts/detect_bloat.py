#!/usr/bin/env python3
"""
Bloat Detection — AST-sound dead-code analysis for SKUEL semantics.
===================================================================

Finds dead code that generic tools cannot express:

- Event lifecycle: events defined but never published, subscribed but never
  published, published but never subscribed (the publish/subscribe semantics
  live in SKUEL's event bus, not in Python's import graph).
- Service-method liveness: Vulture as the liveness engine, post-filtered
  through SKUEL dynamic-dispatch knowledge (route-factory templates,
  relationship-registry method names, dispatch tables).
- Prompt-template backlog: PLANNED_TEMPLATES entries with no render site
  (full report only).
- Embedding field-map backlog: EMBEDDING_FIELD_MAPS entries whose type has no
  event class in EMBEDDING_EVENT_TYPES — "hollow" maps, nothing builds text for
  them — audited against PLANNED_EMBEDDING_MAPS (full report only).

Scope is EXACTLY those four subjects. Dataclasses, fields, enum members, and
config knobs are never examined — a clean run is not evidence they are live.
Inert fields are found by review, not by this tool.

Design rules (mirrors the SKUEL linter's structural-soundness discipline):

- AST only — no regex over source. Docstring examples are inert for free.
- No cross-file dataflow. An event constructed in one file and published from
  another is reported as UNVERIFIED ("constructed but publication not
  structurally traceable"), never as dead. A tool that lies is worse than none.
- Over-approximation is only allowed in the safe direction: it may suppress a
  dead-code accusation, never create one.
- No silent caps: everything the analysis could not resolve is counted and
  printed in the Limitations section.
- Unwired by intent is not bloat: staged work registered in PLANNED_EVENTS /
  PLANNED_METHODS / PLANNED_TEMPLATES / PLANNED_EMBEDDING_MAPS reports in its
  own PLANNED tier — a visible completion to-do list that never fails --check.
  Exactly THREE things fail it, all provable absence with no inference (ruled
  2026-08-29): a registry entry's subject is GONE — a key pointing at nothing
  is a lie about the backlog; an entry's ``blocked_by`` pointer resolves to no
  deferred-work.md heading — a pointer at nothing is the same lie about the
  blocker; or a hollow embedding field map has NO registration at all — an
  unregistered hollow map is indistinguishable from an accident, which is the
  reason the registry exists.
  "It looks wired now" NEVER gates, in any tier. Every liveness engine in this
  module over-approximates by design — vulture matches by name, the template
  render collector is receiver-blind, publish resolution uses a file-scoped
  variable index and class registries, an event class in EMBEDDING_EVENT_TYPES
  is not a producer that passes the type — because the safe-direction rule
  above permits over-approximation only to SUPPRESS an accusation. Gating on
  such a signal inverts that rule and fails --check on honest staged work,
  clearable only by deleting the entry. So a became-live signal is reported as
  MASKED: printed, never demanded. There is deliberately no PLANNED_FIELDS for
  dataclass fields, enum members or config knobs: the PLANNED tiers stay honest
  only because stale keys are audited, and there is no field scanner to audit
  with. PLANNED_EMBEDDING_MAPS is the one field-shaped tier, and it is
  auditable where a general field registry is not: its subject is a KEY of a
  known dict literal, and the hollow set it annotates is DERIVED at run time
  (``set(EMBEDDING_FIELD_MAPS) - set(EMBEDDING_EVENT_TYPES)``, both read by
  AST) rather than copied. Every entry is a
  PlannedEntry: a Readiness (READY = the completing change is fully specified
  and no decision stands before it; DELAYED = waiting on a product decision
  or on a surface that does not exist yet), the reason, ``since`` — the
  staging-decision date, structured — and optionally ``blocked_by``: a POINTER
  at the deferred-work.md section that holds the why (its heading's core text),
  never a restatement of it, verified against the live file on every run. Each
  examined tier prints an aging summary (entry count + oldest ``since``, split
  by readiness) that scrapes nothing from prose. The PLANNED block prints READY
  first; ``--ready`` prints
  only that slice; a READY entry staged longer than READY_AGING_DAYS gets an
  INFO ``planned-ready-aging`` finding beside it (a DELAYED entry aging is
  expected — a READY one aging is the signal). Advisory, never gates.

Advisory by default (exit 0). ``--check`` exits 1 on surviving WARNING
findings — wired as ./dev quality check 7 and the CI lint job's dead-code
gate. PLANNED registration is the escape hatch for deliberately staged work.

Usage:
    uv run python scripts/detect_bloat.py
    uv run python scripts/detect_bloat.py --events-only
    uv run python scripts/detect_bloat.py --methods-only
    uv run python scripts/detect_bloat.py --ready
    uv run python scripts/detect_bloat.py --verbose --json
"""

import argparse
import ast
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from pathlib import Path
from typing import ClassVar, NamedTuple

from core.models.enums.entity_enums import EntityType
from core.utils.terminal_colors import Colors

ROOT = Path(__file__).resolve().parent.parent

# Production code that confers liveness. tests/ is parsed separately and only
# ever contributes annotations ("published in tests"), never liveness.
FIRST_PARTY_ROOTS = ["core", "adapters", "ui", "services_bootstrap", "main.py"]
EXCLUDED_PARTS = {"__pycache__", "archive"}

EVENTS_PACKAGE = ROOT / "core" / "events"
EVENT_ROOT_BASE = "BaseEvent"

# The anchor file for PlannedEntry.blocked_by: a pointer must name one of its
# ``## `` / ``### `` headings. Read ONCE per run (main), never per tier.
DEFERRED_WORK = ROOT / "docs" / "roadmap" / "deferred-work.md"

# A READY entry staged for MORE than this many days is reported as
# ``planned-ready-aging`` — INFO, advisory, never gates. 90 days is one quarter:
# deferred-work.md § Review Schedule walks the backlog on that cadence, so a
# READY entry older than this has outlived a review without being wired or
# deleted. A DELAYED entry aging is expected (it waits on something other than
# the wiring); a READY one aging is the one signal worth a finding.
READY_AGING_DAYS = 90


class Readiness(Enum):
    """Whether a PLANNED entry can be picked up today.

    READY: the completing change is fully specified and no decision stands
        before it — a fresh context could execute it without inventing a
        design or asking. In practice the live half already exists (a
        consumer polling an empty table, a detail page rendering the field,
        the ADD route of an add/remove pair) and only the producer, the write
        form, or the mirror route is missing.
    DELAYED: waiting on a product decision, a ruling, or a surface (page,
        panel, subsystem) that does not exist yet — something other than the
        wiring itself has to happen first.
    """

    READY = "ready"
    DELAYED = "delayed"


@dataclass(frozen=True)
class PlannedEntry:
    """One staged subject in a PLANNED registry.

    ``readiness`` is required with no default: the cost of the dimension is
    that every future entry classifies itself, and a required constructor
    argument is the only enforcement that cannot be forgotten. ``since`` is
    the date of the STAGING DECISION — the first ruling, never a later
    re-ruling — structured so the aging summary reads it instead of scraping
    ISO dates out of prose (which missed 74% of PLANNED_METHODS). ``reason``
    keeps the tier's standing contract: it must name what completes the entry.

    ``blocked_by`` is a POINTER, never prose: the core text of the
    deferred-work.md ``##`` / ``###`` heading whose section holds WHY the entry
    waits. A reason that restates that section is two copies of one fact and
    one will rot; the pointer is verified against the live file on every run
    (``audit_blocked_by`` — a dangling one is a WARNING and fails --check). Core
    text is what ``normalize_heading`` returns, applied to BOTH sides: backticks
    stripped, one trailing parenthetical dropped (the ``(REGISTERED … — ruled …)``
    status suffix), whitespace collapsed — so "HabitMissed — Publisher-less
    Chain" resolves whatever suffix the heading carries. Positional after
    ``since`` so the registries' ``PlannedEntry(Readiness.X, "…", since=…)``
    form is untouched; pass it by keyword.
    """

    readiness: Readiness
    reason: str
    since: date
    blocked_by: str | None = None


# Exemptions require a documented reason (audit_route_security.py convention).
# Exempted findings are still printed, collapsed — never hidden.
EXEMPTED_EVENTS: dict[str, str] = {}
# Keyed "relative/path.py::method_name".
# ⚠ EXEMPTED_METHODS has no stale audit: a key whose method is deleted is never
# reported. That gap is why the two entries below sat mis-tiered in
# PLANNED_METHODS (borrowing its audit) until 2026-08-29 — they are LIVE, not
# staged: each one's only caller sits in scripts/, outside FIRST_PARTY_ROOTS by
# design, so vulture reports it unused. An exemption is the honest register for
# "the scanner cannot see the caller"; there is nothing to wire.
EXEMPTED_METHODS: dict[str, str] = {
    "core/services/embeddings_service.py::stamp_embedding_hashes": (
        "LIVE — called only by scripts/generate_embeddings_batch.py --stamp-hashes "
        "(ADR-074 §8 one-shot hash rollout), outside the scanner's production roots"
    ),
    "core/services/ingestion/reference_ingestion.py::ingest_book": (
        "LIVE — called only by scripts/ingest_canon_book.py (the canon Phase-2 admin "
        "ingest door), outside the scanner's production roots; becomes an in-app "
        "caller when a canon management route/UI is built (Phase 3+)"
    ),
    "core/services/ps/ps_mastery_service.py::reconcile_step_mastery": (
        "LIVE — called only by scripts/reconcile_learning_progress.py "
        "(./dev reconcile-learning-progress), outside the scanner's production roots: "
        "the one-shot that closes a step-mastery gap the best-effort KnowledgeMastered "
        "handler left (every Ku mastered, no step edge) through the same writer"
    ),
    "core/services/goals/goals_progress_service.py::reconcile_goal_tallies": (
        "LIVE — called only by scripts/reconcile_goal_tallies.py "
        "(./dev reconcile-goal-tallies), outside the scanner's production roots: the "
        "one-shot that recomputes a TASK_BASED or HABIT_BASED goal the best-effort "
        "GoalContributionsChanged / GoalHabitsChanged handlers left behind, through the "
        "same locked recompute"
    ),
    "core/services/lp/lp_progress_service.py::reconcile_enrollment_progress": (
        "LIVE — called only by scripts/reconcile_learning_progress.py "
        "(./dev reconcile-learning-progress), outside the scanner's production roots: "
        "the one-shot that recounts an enrollment the best-effort LearningPathStarted "
        "handler left with no recorded progress, through the same write"
    ),
    "core/services/askesis/intent_classifier.py::classify_intent_scored": (
        "LIVE — called only by the two eval instruments "
        "(scripts/eval_askesis_chunk_draw.py, scripts/eval_intent_classification.py), "
        "outside the scanner's production roots. The observable counterpart to the "
        "fail-soft classify_intent: it reports the confidence score and refuses a "
        "degraded exemplar set, so a measurement cannot mistake an outage for a "
        "finding. Gains in-app callers only if a caller needs the SCORE; activating "
        "the classifier (roadmap § askesis-intent-classification-activation, PR-2) "
        "does not, because the branches read the intent alone"
    ),
}

# Planned code: structurally dead TODAY, by intent — staged work awaiting its
# wiring, not abandonment. One Path Forward demands deleting abandoned code;
# staged work instead gets its own PLANNED tier here: still printed (it is a
# completion to-do list), never counted as dead, never fails --check. The
# reason must name what completes it. An entry whose subject is GONE is stale,
# FAILS --check, and must be removed. An entry that merely LOOKS wired is masked
# — printed, never demanded — because no engine here can attribute the signal.
# Every entry is a PlannedEntry: it declares its Readiness (READY / DELAYED)
# and its ``since`` — the staging-decision date, structured, never scraped —
# and may point (``blocked_by``) at the deferred-work.md section that holds its
# blocker instead of restating it; a pointer at nothing FAILS --check too.
PLANNED_EVENTS: dict[str, PlannedEntry] = {
    # ADR-074 wired the curriculum embedding events through the
    # embedding_publisher chokepoint (Ku/PathStep/LearningPath via the
    # ingestion post-persist step + in-app creates; Exercise via
    # ExerciseService). ResourceEmbeddingRequested is structurally live via
    # the same chokepoint but has no producer that passes RESOURCE yet —
    # see the note on EMBEDDING_EVENT_TYPES in embedding_publisher.py.
    "HabitMissed": PlannedEntry(
        Readiness.DELAYED,
        "publish-side missed-habit detection never built (no publisher in ANY commit); "
        "subscriber wiring in services_bootstrap/_event_wiring.py is intentional staging. "
        "RULED keep-staged 2026-08-28 (Mike) — its siblings add_change_handler and "
        "get_recommended_next_action were DELETED 2026-08-29 (the PR after #1179); this "
        "one earns a deferred-work.md row (the publisher's constraints and candidate "
        "shapes live there, not here)",
        since=date(2026, 6, 10),
        blocked_by="HabitMissed — Publisher-less Chain",
    ),
    # Campaign 18 (2026-06): events with subscribers but no publisher — staging
    "KnowledgeCreated": PlannedEntry(
        Readiness.DELAYED,
        "publish-side never built; subscribers wired in metrics_event_handler + "
        "_event_wiring — fire when a Ku or PS is created/ingested and downstream "
        "knowledge-tracking consumers need it, or delete the chain",
        since=date(2026, 6, 17),
    ),
}
# Habits dead-code campaign (2026-06): staged habit capabilities kept by
# deliberate decision — each reason names the wiring that completes it.
_HABITS_DUE_TODAY = PlannedEntry(
    Readiness.DELAYED,
    "sole home of frequency-based due-ness — staged daily-planning capability; "
    "wire into daily planning/dashboard or delete the frequency lens",
    since=date(2026, 6, 10),
)
_HABITS_SCHED_CREATE = PlannedEntry(
    Readiness.DELAYED,
    "scheduling-aware habit creation staged; wire a route/UI entry point that "
    "creates habits with capacity checks",
    since=date(2026, 6, 10),
)
# The semantic-reading writes (the four domains' create_semantic_*_relationship →
# SemanticRelationshipLinker → merge_semantic_edge): what a door must handle before
# it reaches one, measured on the writer.
_SEMANTIC_DOOR_PRECONDITIONS = (
    "Before a door reaches it: (a) a reading written before the owner's link makes that "
    "link's write answer created=False (write_link), so the link is never credited; "
    "(b) a reading laid onto a grounding-inferred edge is deleted with it by the grounding "
    "removal door, which logs the reading's confidence as calibration data; (c) the write "
    "checks registry labels only (merge_semantic_edge), not the far end's owner or "
    "publication, so the door admits the far end through the link-edge guard"
)
_HABITS_SEMANTIC = PlannedEntry(
    Readiness.DELAYED,
    "semantic habit→Ku/skill reading staged; wire a semantic-link route/UI. "
    + _SEMANTIC_DOOR_PRECONDITIONS,
    since=date(2026, 6, 10),
)
_HABITS_ORCHESTRATION = PlannedEntry(
    Readiness.DELAYED,
    "goal/Ku/principle orchestration surface staged; wire link + skill routes "
    "or fold into relationship routes",
    since=date(2026, 6, 10),
)
_TASKS_LEARNING_METRICS = PlannedEntry(
    Readiness.DELAYED,
    "per-task learning-metrics surface staged (ruled keep-and-register 2026-10-03). "
    "Before any wiring, decide whether it is worth building at all — nothing consumes "
    "it and delete is still a valid outcome. If kept: both methods read every user's "
    "tasks with no viewer, so they take user_uid and scope the read first, then wire a "
    "route or an Askesis consumer",
    since=date(2026, 10, 3),
)
# Registered by hand: the facade delegates by the same name and the service calls the
# scorer, so vulture sees each one used.
_TASKS_LEARNING_RELEVANCE = PlannedEntry(
    Readiness.DELAYED,
    "a learner's tasks ranked by the knowledge they apply on a current or next step of "
    "their active paths (TasksService the one facade delegation, LpPosition."
    "assess_task_relevance the scorer) — no production code builds an LpPosition and no "
    "surface calls it; a surface that shows a learner the tasks serving their path wires it "
    "(name-collision masked, so by hand)",
    since=date(2026, 11, 28),
)
# Registered by hand: each name is also defined on the shared knowledge service and its
# protocol, so vulture cannot attribute a call to these definitions.
_FACADE_KNOWLEDGE_DELEGATION = PlannedEntry(
    Readiness.DELAYED,
    "the Shared Signal consultation surface (SHARED_SIGNAL_PATTERN.md): the four "
    "knowledge methods every Activity facade inherits from "
    "KnowledgeIntelligenceDelegationMixin, each a one-line delegation to the facade's "
    "required knowledge_intelligence. No route, Askesis tool or service calls a facade's "
    "knowledge methods; the shared service's one live consumer, ProgressReportGenerator, "
    "holds it directly. A route or an Askesis tool that consults a facade wires them "
    "(name-collision masked, so by hand)",
    since=date(2026, 11, 29),
)
_HABITS_INSIGHTS = PlannedEntry(
    Readiness.DELAYED,
    "habit analytics/AI insight surface staged; wire an insights UI or Askesis consumer",
    since=date(2026, 6, 10),
)
# Principles dead-code campaign (2026-06): staged principle capabilities kept
# by deliberate decision — each reason names the wiring that completes it.
_PRINCIPLES_ASSESS = PlannedEntry(
    Readiness.READY,
    "single-track self-assessment staged — the ONLY post-create writer of "
    "alignment_history, which the detail page already renders; wire an assess "
    "route/UI (dual-track check-ins live separately in dual_track_checkins)",
    since=date(2026, 6, 11),
)
_PRINCIPLES_INSIGHTS = PlannedEntry(
    Readiness.DELAYED,
    "principle analytics/AI insight surface staged; wire an insights UI or Askesis consumer",
    since=date(2026, 6, 11),
)
# Events dead-code campaign (2026-06): staged event capabilities kept by
# deliberate decision — each reason names the wiring that completes it.
_EVENTS_ATTENDEES = PlannedEntry(
    Readiness.DELAYED,
    "attendee surface staged, retargeted onto the ADR-086 attendance design "
    "((User)-[:ATTENDS {joined_at, role, added_by, status}]->(Event), invite->accept consent "
    "state machine, actor from the auth layer); wire attendee routes/UI on the event detail "
    "page (wiring obligations recorded in ADR-086: self-add eligibility gate, OWNER_OR_ATTENDEE "
    "visibility, creator auto-attend, ghost filter, max_attendees, role enum)",
    since=date(2026, 6, 11),
)
_EVENTS_ORCHESTRATION = PlannedEntry(
    Readiness.DELAYED,
    "goal/Ku link + context-aware create surface staged; create_event_with_context is "
    "the ONLY knowledge-practice-at-create writer (KnowledgePracticedInEvent); wire link "
    "routes/UI or fold into relationship routes",
    since=date(2026, 6, 11),
)
_EVENTS_SCHEDULING = PlannedEntry(
    Readiness.DELAYED,
    "conflict-detection + recurring-instance-expansion surface staged; wire a conflict-check "
    "UI and a recurrence expansion route, or fold conflicts into "
    "CalendarOptimizationOrchestrator (cross-domain slot view)",
    since=date(2026, 6, 11),
)
_HABIT_EVENT_AUTOMATION = PlannedEntry(
    Readiness.DELAYED,
    "bulk habit→event automation staged on the LIVE HabitEventScheduler (single-habit "
    "schedule_events_for_habit is routed via orchestration_routes.py); wire bulk-scheduling/"
    "routine/template routes or a scheduler cron",
    since=date(2026, 6, 11),
)
_HUB_CRITICAL_PATH = PlannedEntry(
    Readiness.DELAYED,
    "hub method 2 (the critical path to the life path) reads the context only — the "
    "walk through the LP structure (steps in order, prerequisite chains back from the "
    "life path's terminal knowledge) waits on the two LP backend methods ruled build, "
    "not now; wire the walk when they land",
    since=date(2026, 10, 8),
    blocked_by="LP Recommendation Backend Methods — Ruled *Build, Not Now*",
)
_ASKESIS_HUB_DOOR = PlannedEntry(
    Readiness.DELAYED,
    "Askesis' door onto a hub method: builds the hub from a RichUserContext and asks "
    "the method of the same name; no route calls it. The Insights cards are the hub "
    "methods' first door; this wrapper becomes live when the Askesis conversation "
    "reaches the method by tool-selection (a catalog entry in "
    "core/services/askesis/query_tools.py that calls it)",
    since=date(2026, 10, 8),
    blocked_by="Askesis Intelligence Doors — the Hub Methods' Second Door",
)
_ZOOM_LENS_FILTER_HALF = PlannedEntry(
    Readiness.DELAYED,
    "the zoom lens's select / sort / metadata half: the group, sort_by, facets and "
    "compute_metadata arguments the eight get_filtered_context facades pass. The one "
    "caller (daily_planning) passes status_filter='all', never sort_by, and reads stats "
    "only — the stats half is live; the rest is the typed, vetted per-domain read an "
    "Askesis tool-selection entry would call ('my overdue tasks by due date'), answered "
    "in the list page's own words (the six Activity facades select through the "
    "ListView the page reads, core/utils/activity_list_views.py); ruled keep, 2026-10-08",
    since=date(2026, 10, 8),
    blocked_by="Askesis Intelligence Doors — the Hub Methods' Second Door",
)
# User dead-code campaign (2026-06): staged user-context capabilities kept by
# deliberate decision — each reason names the wiring that completes it.
_USER_PRINCIPLE_INTEGRATION = PlannedEntry(
    Readiness.DELAYED,
    "staged rich-context principle-integration read surface — the populator fills "
    "principle_guided_choice_counts/principle_choice_satisfaction_avg/"
    "recent_principle_aligned_choices and SKUEL018 mandates these accessors as the "
    "read path; wire a profile/insights/Askesis consumer (the principle page reads "
    "the same tally through PrinciplesBackend.get_principle_choice_outcomes)",
    since=date(2026, 6, 11),
)
# Choices dead-code campaign (2026-06): staged choice capabilities kept by
# deliberate decision — each reason names the wiring that completes it.
_CHOICES_GRAVITY = PlannedEntry(
    Readiness.DELAYED,
    "goal/habit/principle link surface staged; wire link routes/UI or fold into relationship routes",
    since=date(2026, 6, 11),
)
_CHOICES_SEMANTIC = PlannedEntry(
    Readiness.DELAYED,
    "semantic choice→Ku reading staged; wire a semantic-link route/UI or fold into "
    "relationship routes. " + _SEMANTIC_DOOR_PRECONDITIONS,
    since=date(2026, 6, 11),
)
_CHOICES_QUICK_METRICS = PlannedEntry(
    Readiness.DELAYED,
    "fast-path decision screening staged (ChoiceRelationships.fetch-based quick metrics, "
    "the LIVE get_decision_intelligence is the full typed-reader lens); wire a dashboard "
    "quick-view or batch complexity filter consuming it",
    since=date(2026, 6, 11),
)
_CHOICES_DECISION_PATTERNS = PlannedEntry(
    Readiness.DELAYED,
    "period decision-pattern reads (averages of stored confidence, satisfaction and "
    "decision quality; correlations empty until a method is chosen) staged; wire an "
    "insights card or Askesis reader consuming them",
    since=date(2026, 11, 8),
)
# Goals dead-code campaign (2026-06): staged goal capabilities kept by
# deliberate decision — each reason names the wiring that completes it.
_GOALS_GRAVITY = PlannedEntry(
    Readiness.DELAYED,
    "semantic goal→Ku reading staged (link_goal_to_knowledge is the LIVE goal→Ku link, "
    "link_goal_to_habit the LIVE essentiality write path); wire a semantic-link route/UI "
    "or fold into relationship routes. " + _SEMANTIC_DOOR_PRECONDITIONS,
    since=date(2026, 6, 11),
)
# Activity links arc (2026-10): a principle's support of a goal is unlinked at the
# service; the page controls that call it are the arc after (R8).
_GOAL_PRINCIPLE_UNLINK = PlannedEntry(
    Readiness.DELAYED,
    "service-level unlink of a principle from a goal; waits on the link/unlink page "
    "controls arc (docs/roadmap/activity-links-follow-ons.md § 1)",
    since=date(2026, 10, 5),
    blocked_by="Activity Links Follow-ons — Link Doors, Unwritten Links, Same-Type Pairs",
)
# Activity links arc (2026-10): a principle's informing link to a choice is unlinked at
# the service; the page controls that call it are the arc after (R8).
_CHOICE_PRINCIPLE_UNLINK = PlannedEntry(
    Readiness.DELAYED,
    "service-level unlink of a principle from a choice; waits on the link/unlink page "
    "controls arc (docs/roadmap/activity-links-follow-ons.md § 1)",
    since=date(2026, 10, 5),
    blocked_by="Activity Links Follow-ons — Link Doors, Unwritten Links, Same-Type Pairs",
)
# Activity links arc (2026-10, PR 4): a task's or an event's contribution to a goal is
# unlinked at the service; the page controls that call it are the arc after (R8).
_GOAL_CONTRIBUTION_UNLINK = PlannedEntry(
    Readiness.DELAYED,
    "service-level unlink of a task's or an event's contribution to a goal; waits on "
    "the link/unlink page controls arc (docs/roadmap/activity-links-follow-ons.md § 1)",
    since=date(2026, 10, 6),
    blocked_by="Activity Links Follow-ons — Link Doors, Unwritten Links, Same-Type Pairs",
)
# A habit event marked missed (cancelled, out of its goals' tally). The method is the
# status write and its announcements; no route or scheduler reaches it yet.
_HABIT_EVENT_MISSED = PlannedEntry(
    Readiness.DELAYED,
    "mark a habit-reinforcing event missed (cancelled, with the miss note); waits on a "
    "door — a route, or a sweep of past scheduled habit events — to call it",
    since=date(2026, 10, 6),
)
_GOALS_INSIGHTS = PlannedEntry(
    Readiness.DELAYED,
    "goal analytics/AI insight surface staged (feasibility, what-if scenarios, "
    "LLM strategy); wire an insights UI or Askesis consumer",
    since=date(2026, 6, 11),
)
_GOAL_TASK_AUTOMATION = PlannedEntry(
    Readiness.DELAYED,
    "bulk goal→task automation staged on the LIVE GoalTaskGenerator (single-goal "
    "generate_tasks_for_goal is routed via orchestration_routes.py); wire bulk/"
    "critical-task/template routes or a planner cron",
    since=date(2026, 6, 11),
)
# Tasks dead-code campaign (2026-06): staged task capabilities kept by
# deliberate decision — each reason names the wiring that completes it.
_TASKS_ASSIGNMENT = PlannedEntry(
    Readiness.DELAYED,
    "task-assignment surface staged — reads (Task)-[:ASSIGNED_TO]->(User); the writer "
    "assign_task_to_user (progress service + facade) is its staged dependency with no "
    "route/UI; wire assign/queue routes (teacher→student shape) or delete the surface",
    since=date(2026, 6, 11),
)
_TASKS_BULK = PlannedEntry(
    Readiness.DELAYED,
    "bulk completion staged — sole publisher of TasksBulkCompleted, whose subscriber "
    "(task event handler batch-pattern classification) is live, and fans out per-row "
    "TaskCompleted for the transitioning rows; wire a multi-select complete route/UI",
    since=date(2026, 6, 11),
)
_TASKS_INSIGHTS = PlannedEntry(
    Readiness.DELAYED,
    "task analytics/AI insight surface staged; wire an insights UI or Askesis consumer",
    since=date(2026, 6, 11),
)
_TASKS_BEHAVIORAL_INSIGHTS = PlannedEntry(
    Readiness.DELAYED,
    "task behavioral-insight surface staged; wire an insights UI or Askesis consumer "
    "— but a design call comes first: its completion-hour analysis reads "
    "task.completed_at, which Task does not have (it stores only its completion day, "
    "completion_date), so the analysis has no data until someone decides to record "
    "a completion time",
    since=date(2026, 6, 11),
)
_TASKS_GRAVITY = PlannedEntry(
    Readiness.DELAYED,
    "semantic task/Ku link staged — the plain task→Ku edges are live "
    "(link_task_to_knowledge / link_task_to_prerequisite_knowledge, called by "
    "GoalTaskGenerator for the tasks POST /goals/generate-tasks and "
    "POST /api/context/goal/tasks create); wire a semantic-link route/UI or fold into "
    "relationship routes. " + _SEMANTIC_DOOR_PRECONDITIONS,
    since=date(2026, 6, 11),
)
_PS_SEMANTIC_INFER = PlannedEntry(
    Readiness.DELAYED,
    "transitive-inference lens staged (confidence-filtered reasoning chains over semantic "
    "edges); wire an explore/intelligence inference surface",
    since=date(2026, 6, 11),
)
_PS_AI_UNROUTED = PlannedEntry(
    Readiness.DELAYED,
    "PsAIService method with no AIRouteSpec and no caller (the PsService delegation "
    "beside it is the same entry) — the AI tier is staged behind its first UI surface; "
    "a spec in AI_ROUTE_SPECS routes it and retires this entry",
    since=date(2026, 9, 29),
    blocked_by="AI Tier Consumer",
)
_PS_GUIDANCE = PlannedEntry(
    Readiness.DELAYED,
    "guidance-strength lens staged (principles 40% + choices 60% weighted score; backend "
    "fetch_guidance_counts stays); compose into get_domain_insights like the live "
    "practice_completeness lens, or a PS detail-page guidance indicator",
    since=date(2026, 6, 11),
)
_PS_PREREQUISITE_ANALYSIS = PlannedEntry(
    Readiness.DELAYED,
    "a learner's gap analysis on a target step and the read under it: "
    "PsService.analyze_knowledge_gaps -> PsGraphService.get_prerequisite_chain -> "
    "find_prerequisites -> the backend's find_prerequisite_chain, with "
    "query_user_mastery_for_prereqs for the learner's edges (completed is the MASTERED edge, "
    "in progress an IN_PROGRESS edge alone). No route reaches it. /stats' "
    "prerequisite_count reads PsService.get_prerequisite_chain, the live chain behind the "
    "prerequisites door, which shares a name with the graph service's method and no code. "
    "What this read holds that the live one does not: an edge's confidence and validity "
    "window. Before it gets a door it must walk REQUIRES_STEP as well as REQUIRES_KNOWLEDGE, "
    "keep more than a chain's last node, keep a Ku (the read hands one over as its model; "
    "the service drops it), compose the publication gate, stop reporting a failed source "
    "read as not-found, and keep its steps as models (the chain makes each a dict of its "
    "fields). Wire it when a "
    "page shows a learner what stands between them and a step (Mike ruled staged 2026-11-07)",
    since=date(2026, 11, 7),
)
# Registered by hand: each name is defined or loaded elsewhere too (PsIntelligenceBackend,
# its port, a readiness property), so vulture never lists these definitions.
_PS_READINESS = PlannedEntry(
    Readiness.DELAYED,
    "step readiness against a caller's completed set (REQUIRES_STEP only; backend "
    "fetch_prerequisite_step_uids stays); create_lp_position's readiness_map is the slot it "
    "fills and nothing passes one — a learning-path surface that orders steps by readiness wires it",
    since=date(2026, 11, 5),
)
_PS_EXISTENCE_CHECKS = PlannedEntry(
    Readiness.DELAYED,
    "yes/no edge reads for a PS detail-page indicator (the backend's same-named reads stay); "
    "get_domain_insights already answers the practice half with counts, so a surface that "
    "wants only the flag wires these",
    since=date(2026, 11, 5),
)
_PRIORITY_SCORING = PlannedEntry(
    Readiness.DELAYED,
    "priority-scoring machinery staged: the six Activity scorers, the eight get_prioritized "
    "methods (TasksService the one facade delegation) and get_standalone_steps — no route hands "
    "SearchRouter a user_context and nothing calls the rest; a surface that ranks a user's "
    "activities wires it and retires the keys it reaches (name-collision masked, so by hand)",
    since=date(2026, 10, 10),
    blocked_by="Priority Scoring — the Ranking No Route Asks For",
)
_LP_REVERSE_LOOKUP = PlannedEntry(
    Readiness.DELAYED,
    "LP reverse-lookup lens staged (full chain: service wrapper + protocol member + backend "
    "query, no live equivalent at LP grain); wire a goal-detail 'aligned learning paths' / "
    "ku-detail 'paths teaching this' consumer",
    since=date(2026, 6, 11),
)
_LP_ADAPTIVE_SEQUENCE = PlannedEntry(
    Readiness.DELAYED,
    "weighted learning sequence staged: no surface calls it, and typical_learning_order has "
    "no writer, so its ORDER BY reads the 999 default — and sorts rows of one path that all "
    "return the same node list. A writer for the field plus a reshape to choose among paths "
    "by order completes it; the surface that shows a start-to-goal sequence wires it",
    since=date(2026, 10, 10),
    blocked_by="LP Adaptive Reads Await an Edge-Weight Writer",
)
_LP_ADAPTIVE_NEXT_STEP = PlannedEntry(
    Readiness.DELAYED,
    "weighted next step staged: no surface calls it, and no live ENABLES_KNOWLEDGE edge "
    "carries confidence / strength / difficulty_gap, so every candidate scores the coalesce "
    "constants and LIMIT 1 breaks the tie. A writer for the edge fields completes it; the "
    "unweighted 'next enabled step' is live in the ZPD proximal zone meanwhile",
    since=date(2026, 10, 10),
    blocked_by="LP Adaptive Reads Await an Edge-Weight Writer",
)
_LP_ADAPTIVE_RECOMMENDED = PlannedEntry(
    Readiness.DELAYED,
    "weighted step recommendations staged: no surface calls it, and every returned weight "
    "is its coalesce default (difficulty_gap 0.3, semantic_distance 0.5), so the "
    "max_difficulty filter passes all or nothing. A writer for the edge fields completes "
    "it; a recommendations surface wires it",
    since=date(2026, 10, 10),
    blocked_by="LP Adaptive Reads Await an Edge-Weight Writer",
)
_DSL_EXTRACTION_PREVIEW = PlannedEntry(
    Readiness.DELAYED,
    "extraction preview lens staged — extract_and_create went live as the "
    "Pipeline.EXTRACT_ACTIVITIES branch (ADR-069 PR-1) but the no-create preview has no UI "
    "consumer yet; wire a 'preview what this entry would create' panel on the entry submit/"
    "detail page calling preview_extraction before the user commits to processing",
    since=date(2026, 6, 12),
)
_LIFEPATH_WORD_ACTION = PlannedEntry(
    Readiness.DELAYED,
    "words-vs-actions integrity lens staged — the concept-defining LifePath check "
    "('Are you LIVING what you SAID?'): vision themes vs UserContext action themes, "
    "no live equivalent (the live 5-dimension alignment measures graph edges, not "
    "theme overlap); wire as the words-vs-actions panel on the /lifepath alignment "
    "dashboard next to the live dimension breakdown",
    since=date(2026, 6, 12),
)
_REPORT_COMPLETION_STATS = PlannedEntry(
    Readiness.DELAYED,
    "learning-loop completion-rate read surface staged — submissions with/without reports + "
    "total reports received over REPORT_FOR edges; wire a progress/dashboard consumer "
    "(Mike ruled PLANNED 2026-06-12)",
    since=date(2026, 6, 12),
)
_REPORT_EXERCISE_CHAIN = PlannedEntry(
    Readiness.DELAYED,
    "exercise-rooted loop traversal staged — teacher/admin 'everything chained to this "
    "Exercise' (submissions, reports, revised exercises); the entry-rooted twin "
    "get_submission_chain is now wired live (ADR-069 PR-3), this one awaits a teaching-UI "
    "exercise detail view (Mike ruled PLANNED 2026-06-12)",
    since=date(2026, 6, 12),
)
_REPORT_PRIVACY_AUDIT = PlannedEntry(
    Readiness.DELAYED,
    "privacy-transparency surface staged — per-user audit of admin snapshots and shares "
    "granted; the producer side (ActivitySnapshotAccessed audit events) already "
    "publishes; wire a /privacy route + UI per the security posture "
    "(Mike ruled PLANNED 2026-06-12)",
    since=date(2026, 6, 12),
)
_SHARING_VISIBILITY_LADDER = PlannedEntry(
    Readiness.DELAYED,
    "the publish / unpublish writer. `visibility` is public-or-not (ADR-088 §4): the "
    "share links are the one record of who else may open an entity, and the property "
    "is written only at creation (create_entry's request field; the vault door's "
    "`audience: public`, refreshed on re-sync), TEACHER-gated there. This method has "
    "no TEACHER gate of its own — it must gain one before a door reaches it — and "
    "PUBLIC has no reader: the search visibility clause is edge-only and nothing lists "
    "`visibility = 'public'`, so the /submit form's Portfolio destination ships disabled "
    "as 'Coming soon'. Completes with the PUBLIC reader (a portfolio listing), which is "
    "what makes a publish control truthful; a selector without that reader writes a "
    "value nothing honours (Mike ruled PLANNED 2026-06-13; trigger re-ruled 2026-09-21)",
    since=date(2026, 6, 13),
    blocked_by="Sharing HTTP Door — Operations on Existing Shares",
)
# Relationships dead-code campaign (2026-06-13): staged relationship capabilities
# kept by deliberate decision — each reason names the wiring that completes it.
_RELATIONSHIPS_DAILY_PLANNING = PlannedEntry(
    Readiness.DELAYED,
    "generic UserContext planning surface on UnifiedRelationshipService — "
    "get_blocked_for_user has no live caller after the phantom-dispatch repair "
    "(the facade services now supply domain-specific planning methods directly); "
    "wire a cross-domain blocked-item surface or delete (Mike ruled PLANNED 2026-06-13). "
    "Before it gets a caller: a thing held back by knowledge alone never reads as blocked "
    "(half its readiness is the share of prerequisite tasks done, 1.0 with none, and "
    "blocked is under 0.5), and a reason names a uid where a title would read better",
    since=date(2026, 6, 13),
)
_RELATIONSHIPS_HIERARCHY = PlannedEntry(
    Readiness.DELAYED,
    "curriculum multi-hop hierarchy traversal staged (universal hierarchical "
    "pattern) — OrderedRelationshipsMixin is mixed into UnifiedRelationshipService "
    "and the backend impls (get_hierarchical_children_single/two_level/deep) are "
    "live, but no caller invokes the service entry point; wire a curriculum "
    "tree/hierarchy explorer consumer (Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
_RELATIONSHIPS_EXISTS = PlannedEntry(
    Readiness.DELAYED,
    "generic relationship existence-check staged — config-keyed has-any-related "
    "boolean (sibling of the live get_related_uids, over backend count_related); integration-"
    "tested on live Neo4j (LP relationships) but no production caller; wire where "
    "a cheap exists check beats loading UIDs, or fold into the domain relationship "
    "containers (Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
# Askesis dead-code campaign (2026-06-13): Askesis is a LIVE subsystem (the
# answer_user_question conversation pipeline is wired to /api/askesis/ask and
# /askesis/api/submit), but its instance-persistence/management layer and several
# AI/citation/context lenses were never wired. Flagship-maintained direction
# (feedback: Askesis = ZPD-aware companion) — staged, not deleted.
_ASKESIS_INSTANCE_MANAGEMENT = PlannedEntry(
    Readiness.DELAYED,
    "askesis instance persistence/management surface staged — the live conversation "
    "flow only uses get_or_create_for_user (auto-create) + in-memory ConversationContext; "
    "the explicit-create (configured AskesisCreateRequest), settings-update, delete, "
    "multi-instance listing, and conversation-metrics-persist half was never wired. "
    "No superseded loser — these back the placeholder /askesis/settings form (no persist), "
    "/askesis/history, and /askesis/analytics ('coming soon') UIs. Wire settings "
    "persistence + conversation-history/analytics consumers (Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
_ASKESIS_CITATION_QUALITY = PlannedEntry(
    Readiness.DELAYED,
    "askesis citation-quality lens staged — the live citation path is "
    "format_citations_for_askesis → get_citations_for_knowledge_unit (query_processor); "
    "the evidence-count-filtered 'well-supported' selector and the citation-quality "
    "analyzer are unwired lenses over that live bundle with no caller; wire a "
    "citation-quality display / 'well-supported sources' filter (Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
_ASKESIS_CONTEXT_ORCHESTRATION = PlannedEntry(
    Readiness.DELAYED,
    "askesis context-orchestration surface staged — load_askesis_context centralises the "
    "get_askesis → get_rich_unified_context bundle (AskesisContext) for instance-aware "
    "intelligence API routes that were never wired (the live pipeline loads UserContext "
    "inline, instance-free); wire instance-aware intelligence routes consuming it "
    "(Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
# Shared BaseService-mixin dead-code campaign (2026-06-13, campaign 16): the
# common mixins (CRUD, Search, Relationships, TimeQuery, Context) are inherited
# by all domains, so a flagged base-mixin method is
# genuinely uncalled across every inheritor (Vulture name-collision would have
# masked any same-named call). Two pure-plumbing helpers were DELETED (live
# winners exist: inline None-guard / a standalone conversion fn (itself since deleted in Tier 6)); these
# three are feature-shaped surfaces with no superseded loser.
_MIXIN_PREREQUISITE_READ = PlannedEntry(
    Readiness.DELAYED,
    "config-driven prerequisite read, inherited by every BaseService domain and covered by "
    "its unit tests; no production call reaches it. PsService is no BaseService and defines "
    "its own get_prerequisites, and the lateral prerequisites door reads the lateral "
    "service. One half of a symmetric pair with get_enables, and the read twin of "
    "add_prerequisite. Complete when a domain's page needs its configured prerequisites "
    "(registered with the PathStep family, _PS_PREREQUISITE_ANALYSIS, 2026-11-07)",
    since=date(2026, 11, 7),
)
_MIXIN_PREREQUISITE_WRITE = PlannedEntry(
    Readiness.DELAYED,
    "config-driven prerequisite-write half staged — the write twin of the "
    "get_prerequisites read (the mixin read is DomainConfig-wired; it and get_enables "
    "are PLANNED). "
    "No superseded loser: add_relationship is the primitive it composes, and the "
    "lateral create_lateral_relationship writes a route-chosen RelationshipName, "
    "not via the domain prereq config; live prereq edges currently come only from "
    "ingestion (Edge YAML). Wire a prerequisite-edit control on entity detail "
    "pages (Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
_MIXIN_ENABLES_TRAVERSAL = PlannedEntry(
    Readiness.DELAYED,
    "enables-direction traversal — the symmetric inverse of get_prerequisites "
    "(walks the same _prerequisite_relationships edges inward vs outward), a member of the "
    "ADR-023 lateral-getter convenience family (get_prerequisites / get_enables / "
    "get_depends_on / get_blocks) inherited by every curriculum "
    "domain and covered by its own unit test. Its last caller was the GraphQL "
    "knowledge_dependencies resolver, removed in the GraphQL fold; get_prerequisites is "
    "PLANNED too. Retained as the coherent other-half "
    "of a symmetric API — NOT scaffolding toward a specific feature: the cross-topic "
    "'you know X → unlocks Y' signal it was briefly earmarked for was investigated against the "
    "live graph and deleted (was deferred-work #9, 2026-07-25 — no separable nous cross-topic "
    "structure: 6 singleton disjoint bridges, zero MASTERED edges, redundant with the live "
    "entity-level get_cross_domain_synergies). Complete when any consumer needs the inverse "
    "'what does X enable' read (Mike ruled KEEP 2026-07-25)",
    since=date(2026, 7, 25),
)
# NOTE: RelationshipOperationsMixin.get_hierarchy (the generic parents/children
# read over backend.hierarchy_query_raw) was PLANNED here. Tier 2 (#721) added
# HierarchyAPIConfig with a `get_hierarchy` field, called as config.get_hierarchy(uid)
# and populated per-domain with the get_*_hierarchy methods — that same-named
# attribute access name-collides with the mixin method, so vulture stopped
# flagging it and the marking went stale. The mixin method is still genuinely
# unwired (no route calls it; the live path is the per-domain get_*_hierarchy
# over the backend's get_hierarchy), so it was removed per the stale convention. Wire a
# hierarchy explorer/breadcrumb consuming the unified surface to complete it.
_MIXIN_ARRAY_SEARCH = PlannedEntry(
    Readiness.DELAYED,
    "generic array-field search staged — the 'any array field contains value' "
    "generalization of the live search_by_tags (which covers the tags case); no "
    "production caller, in the same unwired-search-surface family as the PLANNED "
    "intelligent_search NL entry point. Wire a faceted array-field filter or fold "
    "into the search box (Mike ruled PLANNED 2026-06-13)",
    since=date(2026, 6, 13),
)
# Keyed "relative/path.py::method_name".
# NOTE (ADR-075): AgentSession.call / AgentChannelRegistry.get were PLANNED here
# between B2 and B3; the detector stopped flagging them (test coverage + name
# collisions), so the markings went stale and were removed per its convention.
# Their production consumer is still B4's LocalAgentVaultAdapter.
# NOTE (act-from arc C5, 2026-08-02): the CalendarTrackable affordance entries
# (core/services/calendar_adapters.py::can_edit et al.) left with the pipeline —
# the arc wired calendar actions through CalendarService + the item modal, so
# the adapters/protocol/converters trio was superseded and deleted whole.

_SEL_JOURNEY_FRAGMENT = PlannedEntry(
    Readiness.DELAYED,
    "HTMX fragment over PsAdaptiveService (journey / per-competency curriculum) "
    "rendered through ui/patterns/curriculum_adaptive.py; the SEL pages that "
    "loaded it are gone and no page loads it today, while the JSON twin "
    "(/api/path-steps/journey, /api/path-steps/curriculum/{category}) is the live "
    "API — wire a journey surface, or delete handler + UI module together",
    since=date(2026, 9, 20),
    blocked_by="SEL Journey Fragments — staged behind a surface not yet designed",
)

_EMBEDDED_FORMS_FRAGMENT = PlannedEntry(
    Readiness.DELAYED,
    "HTMX fragment (and its POST twin) rendering the FormTemplates a PathStep "
    "EMBEDS_FORM through ui/learning_loop/embedded_forms.py; the reading-first "
    "PathStep page loads /exercises and /submissions-and-feedback and dropped "
    "the forms section, so no page loads it today while the EMBEDS_FORM edge, "
    "FormTemplateService.get_forms_for_path_step and the teacher form pages "
    "stay live — re-add the section to /explore/ps/{uid}, or delete handler + "
    "UI module together",
    since=date(2026, 9, 20),
    blocked_by="Embedded Forms Fragment — staged behind the PathStep page that dropped it",
)

# The six Activity whole-set counts — one Cypher aggregate per domain, each
# literal bound to its model's vocabulary
# (tests/integration/test_activity_stats_vocabulary.py).
_ACTIVITY_STATS_FOR_USER = PlannedEntry(
    Readiness.DELAYED,
    "a whole-set count in Cypher, staged; the list pages count the fetched rows in "
    "Python — wire it where a page or Askesis answer wants a user's counts without "
    "fetching the rows",
    since=date(2026, 10, 10),
)
# First cousins over the hierarchy edges. No route or reader asks for them; the
# siblings read is the live twin of shape, not of job.
_LATERAL_COUSINS = PlannedEntry(
    Readiness.DELAYED,
    "derived cousin read (same grandparent, different parent) staged beside the live "
    "derived siblings; give it the user_uid / domain_service pair the other lateral "
    "reads take, then wire a cousins route the way LateralRouteFactory serves siblings, "
    "behind the same anchor check",
    since=date(2026, 10, 10),
)

# One user following another, (User)-[:FOLLOWS]->(User): a social capability staged
# from its read side. UserRelationshipBackend reads the edge; nothing writes it.
_USER_FOLLOWS = PlannedEntry(
    Readiness.DELAYED,
    "the read side of one user following another, (User)-[:FOLLOWS]->(User), "
    "staged: no code writes the edge (live count 0) and no service, route or page "
    "calls these reads. Completing it needs a follow/unfollow writer on "
    "UserRelationshipBackend, a door, a page, and a ruling on what following shows "
    "(ADR-088: the share links are the one record of who sees what). "
    "get_user_summary is held here for its follow counts; its pinned and group "
    "counts read live edges",
    since=date(2026, 11, 12),
)

# A milestone report (a goal achieved, a learning path completed, a habit streak):
# AnalyticsService's three handlers are subscribed and make nothing, and its file
# writer has no caller. The handlers are registered by hand: each name is also defined
# on another service (the goal and habit event handler services, the learning
# recommendation engine) and loaded as an attribute where it is subscribed, so vulture
# cannot attribute a call to these definitions.
_MILESTONE_REPORT = PlannedEntry(
    Readiness.DELAYED,
    "a report made when a learner reaches a milestone, staged: the three handlers are "
    "subscribed (services_bootstrap/_event_wiring.py) and generate and save nothing, "
    "and _save_report, the service's one file writer, has no caller. No page, door or "
    "notification lets a learner open a milestone report, and a saved file's path names "
    "no user. Completing it needs that surface ruled and built first; the handlers then "
    "generate the report and hand it to whatever the surface reads "
    "(the handlers are name-collision masked, so by hand)",
    since=date(2026, 12, 23),
)

PLANNED_METHODS: dict[str, PlannedEntry] = {
    # --- Analytics: the milestone report, waiting on a place a learner opens one ---
    "core/services/analytics_service.py::handle_goal_achieved": _MILESTONE_REPORT,
    "core/services/analytics_service.py::handle_learning_path_completed": _MILESTONE_REPORT,
    "core/services/analytics_service.py::handle_habit_streak_milestone": _MILESTONE_REPORT,
    "core/services/analytics_service.py::_save_report": _MILESTONE_REPORT,
    # --- Entity chunking: staged metadata read path ---
    "core/services/entity_chunking_service.py::get_metadata": PlannedEntry(
        Readiness.DELAYED,
        "read accessor over the live _metadata_cache (populated by "
        "process_content_for_ingestion, counted in get_cache_stats) — unmasked "
        "when the calendar adapters' same-named method left the tree with the "
        "act-from arc C5 deletion (vulture name-collision); wire a chunk-metadata "
        "consumer or delete the accessor",
        since=date(2026, 8, 3),
    ),
    # --- Askesis intent→chunk-type filter: resolver disconnected by PR-2 ---
    "core/services/askesis/context_retriever.py::_intent_to_chunk_types": PlannedEntry(
        Readiness.DELAYED,
        "the staged intent→chunk-type filter's resolver — disconnected by PR-2 of "
        "the activation arc (2026-08-31): retrieve_relevant_context hard-wires "
        "chunk_types=None (ruling 1 — intent shapes the answer, never the draw), so "
        "the map has no production caller (guard tests + eval_askesis_chunk_draw.py "
        "keep it exercised); reconnecting it is the gated filter change, which needs "
        "the content-typing classifier and the thin-draw fallback in the same commit",
        since=date(2026, 8, 31),
        blocked_by="Per-Domain Chunking Knobs + Chunk-Type-Aware Retrieval",
    ),
    # --- Retention: the staged "Avg Retention" analytics tile's only writer ---
    "core/services/user_progress_service.py::record_mastery": PlannedEntry(
        Readiness.DELAYED,
        "the one writer of MASTERED.retention_score, which the /pathways/analytics "
        "'Avg Retention' tile averages — kept as a placeholder ('—') by Mike's ruling "
        "(2026-10-03). No caller: wiring it waits on a retention design (what counts "
        "as revisiting a Ku, how retention decays from mastered_at)",
        since=date(2026, 10, 3),
    ),
    # --- Activity facades: the shared knowledge signal's consultation surface ---
    "core/services/mixins/knowledge_intelligence_mixin.py::get_knowledge_suggestions": (
        _FACADE_KNOWLEDGE_DELEGATION
    ),
    "core/services/mixins/knowledge_intelligence_mixin.py::generate_knowledge_from_entities": (
        _FACADE_KNOWLEDGE_DELEGATION
    ),
    "core/services/mixins/knowledge_intelligence_mixin.py::get_knowledge_prerequisites": (
        _FACADE_KNOWLEDGE_DELEGATION
    ),
    "core/services/mixins/knowledge_intelligence_mixin.py::get_learning_opportunities": (
        _FACADE_KNOWLEDGE_DELEGATION
    ),
    # --- Shared BaseService mixins (campaign 16) ---
    "core/services/mixins/relationship_operations_mixin.py::add_prerequisite": (
        _MIXIN_PREREQUISITE_WRITE
    ),
    "core/services/mixins/relationship_operations_mixin.py::get_prerequisites": (
        _MIXIN_PREREQUISITE_READ
    ),
    # --- Enables-direction traversal, orphaned by the GraphQL fold (2026-07-25) ---
    "core/services/mixins/relationship_operations_mixin.py::get_enables": (
        _MIXIN_ENABLES_TRAVERSAL
    ),
    "core/services/ps_service.py::get_enables": _MIXIN_ENABLES_TRAVERSAL,
    # get_hierarchy removed — name-collision-masked stale marking (see NOTE by
    # _MIXIN_ARRAY_SEARCH); still genuinely unwired, tracked in that comment.
    "core/services/mixins/search_operations_mixin.py::search_array_field": _MIXIN_ARRAY_SEARCH,
    # --- Exercises: teacher-management half (campaign 17) ---
    # --- Habits: due-today machinery (get_all_habits_due_today + by_frequency remain unwired
    # — admin/scheduler scope, not per-user API) ---
    "core/services/habits_service.py::get_all_habits_due_today": _HABITS_DUE_TODAY,
    "core/services/habits_service.py::get_habits_by_frequency": _HABITS_DUE_TODAY,
    # --- Habits: scheduling-aware creation ---
    "core/services/habits_service.py::create_habit_with_scheduling_context": (_HABITS_SCHED_CREATE),
    # --- Habits: goal/Ku orchestration ---
    "core/services/habits/_orchestration_mixin.py::create_with_goal_links": (_HABITS_ORCHESTRATION),
    "core/services/habits/_orchestration_mixin.py::get_skills_developed_by_habits": (
        _HABITS_ORCHESTRATION
    ),
    "core/services/habits/_orchestration_mixin.py::create_semantic_skill_relationship": (
        _HABITS_SEMANTIC
    ),
    "core/services/habits/_orchestration_mixin.py::find_habits_developing_knowledge": (
        _HABITS_ORCHESTRATION
    ),
    # --- Habits: analytics / AI insights ---
    "core/services/habits/_enrichment_mixin.py::get_habits_summary_analytics": (_HABITS_INSIGHTS),
    "core/services/habits/_enrichment_mixin.py::get_habit_trends": _HABITS_INSIGHTS,
    "core/services/habits/_enrichment_mixin.py::get_enriched_learning_summary": (_HABITS_INSIGHTS),
    "core/services/habits/_enrichment_mixin.py::get_enriched_curriculum_metadata": (
        _HABITS_INSIGHTS
    ),
    "core/services/habits/_enrichment_mixin.py::get_enriched_prerequisite_metadata": (
        _HABITS_INSIGHTS
    ),
    # analyze_patterns went LIVE 2026-06-10: /habits/insights-fragment on the habit detail page
    "core/services/habits/habits_search_service.py::get_needing_attention": _HABITS_INSIGHTS,
    "core/services/habits/habits_search_service.py::get_at_risk": _HABITS_INSIGHTS,
    # --- Principles: single-track alignment self-assessment ---
    "core/services/principles/principles_alignment_service.py::assess_with_user_input": (
        _PRINCIPLES_ASSESS
    ),
    # --- Principles: analytics / AI insights ---
    "core/services/principles/_enrichment_mixin.py::get_analytics_summary": (_PRINCIPLES_INSIGHTS),
    # --- Events: attendee surface ---
    "core/services/events/_orchestration_mixin.py::get_event_attendees": _EVENTS_ATTENDEES,
    "core/services/events/_orchestration_mixin.py::add_attendee": _EVENTS_ATTENDEES,
    "core/services/events/_orchestration_mixin.py::remove_attendee": _EVENTS_ATTENDEES,
    # --- Events: cross-domain link / context-aware create ---
    "core/services/events/_orchestration_mixin.py::link_event_to_knowledge": (
        _EVENTS_ORCHESTRATION
    ),
    "core/services/events/_orchestration_mixin.py::link_event_to_habit": (_EVENTS_ORCHESTRATION),
    "core/services/events/_orchestration_mixin.py::create_event_with_context": (
        _EVENTS_ORCHESTRATION
    ),
    # --- Events: conflict detection + recurring instances ---
    "core/services/events/_scheduling_mixin.py::check_conflicts": _EVENTS_SCHEDULING,
    "core/services/events/_scheduling_mixin.py::create_recurring_instances": (_EVENTS_SCHEDULING),
    "core/services/events/events_search_service.py::get_conflicting": _EVENTS_SCHEDULING,
    # --- Events: bulk habit→event automation ---
    "core/services/habit_event_scheduler.py::schedule_events_for_all_habits": (
        _HABIT_EVENT_AUTOMATION
    ),
    "core/services/habit_event_scheduler.py::schedule_streak_maintenance": (
        _HABIT_EVENT_AUTOMATION
    ),
    "core/services/habit_event_scheduler.py::create_habit_routine": _HABIT_EVENT_AUTOMATION,
    "core/services/habit_event_scheduler.py::get_event_templates": _HABIT_EVENT_AUTOMATION,
    # --- The hub methods (UserContextIntelligence): the staged half ---
    "core/services/user/intelligence/learning_intelligence.py::get_learning_path_critical_path": (
        _HUB_CRITICAL_PATH
    ),
    # --- Askesis: the eight wrappers, its door onto the hub methods ---
    "core/services/askesis_service.py::get_daily_work_plan": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::get_optimal_next_path_steps": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::get_learning_path_critical_path": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::get_knowledge_application_opportunities": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::get_unblocking_priority_order": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::get_cross_domain_synergies": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::calculate_life_path_alignment": _ASKESIS_HUB_DOOR,
    "core/services/askesis_service.py::get_schedule_aware_recommendations": _ASKESIS_HUB_DOOR,
    # --- The zoom lens: its filter / sort / metadata half ---
    "core/services/filtered_context.py::build_filtered_context": _ZOOM_LENS_FILTER_HALF,
    # --- User: rich-context principle-integration read surface ---
    "core/services/user/unified_user_context.py::principle_guided_choice_counts_or_empty": (
        _USER_PRINCIPLE_INTEGRATION
    ),
    "core/services/user/unified_user_context.py::principle_choice_satisfaction_avg_or_empty": (
        _USER_PRINCIPLE_INTEGRATION
    ),
    "core/services/user/unified_user_context.py::recent_principle_aligned_choices_or_empty": (
        _USER_PRINCIPLE_INTEGRATION
    ),
    # --- Choices: gravity links (inlined from _relationship_mixin into facade) ---
    "core/services/choices_service.py::link_choice_to_habit": _CHOICES_GRAVITY,
    "core/services/choices_service.py::create_semantic_choice_relationship": _CHOICES_SEMANTIC,
    "core/services/choices_service.py::unlink_choice_from_principle": _CHOICE_PRINCIPLE_UNLINK,
    # --- Choices: fast-path decision screening ---
    "core/services/choices/_analytics_mixin.py::get_quick_decision_metrics": (
        _CHOICES_QUICK_METRICS
    ),
    "core/services/choices/_analytics_mixin.py::batch_analyze_decision_complexity": (
        _CHOICES_QUICK_METRICS
    ),
    # --- Choices: period decision patterns (the facade delegates share each name) ---
    "core/services/choices/_analytics_mixin.py::get_decision_patterns": (
        _CHOICES_DECISION_PATTERNS
    ),
    "core/services/choices/_analytics_mixin.py::get_choice_quality_correlations": (
        _CHOICES_DECISION_PATTERNS
    ),
    "core/services/choices/_analytics_mixin.py::get_domain_decision_patterns": (
        _CHOICES_DECISION_PATTERNS
    ),
    # --- Goals: gravity links (inlined from _relationship_mixin into facade) ---
    "core/services/goals_service.py::create_semantic_goal_relationship": _GOALS_GRAVITY,
    "core/services/goals_service.py::unlink_goal_from_principle": _GOAL_PRINCIPLE_UNLINK,
    "core/services/tasks_service.py::unlink_task_from_goal": _GOAL_CONTRIBUTION_UNLINK,
    "core/services/events/_orchestration_mixin.py::unlink_event_from_goal": (
        _GOAL_CONTRIBUTION_UNLINK
    ),
    "core/services/events/events_habit_integration_service.py::miss_habit_event": (
        _HABIT_EVENT_MISSED
    ),
    # --- Goals: analytics/AI insight surface ---
    "core/services/goals/_orchestration_mixin.py::assess_goal_feasibility": _GOALS_INSIGHTS,
    "core/services/goals/_predictive_mixin.py::run_scenario_analysis": _GOALS_INSIGHTS,
    # suggest_achievement_strategy wired: POST /api/goals/ai/strategy (Theme F)
    # --- Goals: bulk goal→task automation (LIVE GoalTaskGenerator) ---
    "core/services/goal_task_generator.py::get_task_templates": _GOAL_TASK_AUTOMATION,
    # --- Tasks: assignment surface ---
    "core/services/tasks/tasks_search_service.py::get_user_assigned_tasks": _TASKS_ASSIGNMENT,
    # --- Tasks: bulk completion ---
    "core/services/tasks/tasks_core_service.py::complete_tasks_bulk": _TASKS_BULK,
    # --- Tasks: analytics/AI insight surface ---
    "core/services/tasks/_analytics_mixin.py::get_behavioral_insights": (
        _TASKS_BEHAVIORAL_INSIGHTS
    ),
    # generate_task_breakdown wired: POST /api/tasks/ai/breakdown (Theme F)
    # suggest_priority wired: POST /api/tasks/ai/priority-suggestion (Theme F)
    "core/services/tasks/_orchestration_mixin.py::analyze_task_knowledge_impact": (_TASKS_INSIGHTS),
    # --- Tasks: gravity links (inlined into facade) ---
    # create_task_dependency + delete_task_dependency wired live: the task-detail
    # Dependencies section (GET/POST /tasks/{uid}/dependencies*) authors DEPENDS_ON.
    "core/services/tasks_service.py::create_semantic_knowledge_relationship": _TASKS_GRAVITY,
    # --- Tasks: per-task learning metrics ---
    "core/services/tasks_service.py::analyze_task_learning_metrics": _TASKS_LEARNING_METRICS,
    "core/services/tasks_service.py::generate_task_knowledge_insights": _TASKS_LEARNING_METRICS,
    "core/services/tasks/_productivity_mixin.py::analyze_task_learning_metrics": (
        _TASKS_LEARNING_METRICS
    ),
    "core/services/tasks/_productivity_mixin.py::generate_task_knowledge_insights": (
        _TASKS_LEARNING_METRICS
    ),
    # --- Tasks: learning relevance (ranked by the knowledge a task applies) ---
    "core/services/tasks/tasks_learning_service.py::get_learning_relevant_tasks": (
        _TASKS_LEARNING_RELEVANCE
    ),
    "core/services/tasks_service.py::get_learning_relevant_tasks": _TASKS_LEARNING_RELEVANCE,
    "core/models/pathways/lp_position.py::assess_task_relevance": _TASKS_LEARNING_RELEVANCE,
    # --- PS: semantic inference lens ---
    "core/services/ps/ps_semantic_service.py::infer_relationships": _PS_SEMANTIC_INFER,
    # --- PS: guidance-strength intelligence lens ---
    "core/services/ps/ps_intelligence_service.py::calculate_guidance_strength": _PS_GUIDANCE,
    # --- PS: the gap analysis and the prerequisite read under it, no route ---
    "core/services/ps_service.py::analyze_knowledge_gaps": _PS_PREREQUISITE_ANALYSIS,
    "core/services/ps_service.py::find_prerequisites": _PS_PREREQUISITE_ANALYSIS,
    "core/services/ps_service.py::get_prerequisites": _PS_PREREQUISITE_ANALYSIS,
    "core/services/ps/ps_graph_service.py::analyze_knowledge_gaps": _PS_PREREQUISITE_ANALYSIS,
    "core/services/ps/ps_graph_service.py::get_prerequisite_chain": _PS_PREREQUISITE_ANALYSIS,
    "core/services/ps/ps_graph_service.py::find_prerequisites": _PS_PREREQUISITE_ANALYSIS,
    "adapters/persistence/neo4j/_semantic_mixin.py::find_prerequisite_chain": (
        _PS_PREREQUISITE_ANALYSIS
    ),
    "adapters/persistence/neo4j/_knowledge_context_mixin.py::query_user_mastery_for_prereqs": (
        _PS_PREREQUISITE_ANALYSIS
    ),
    "adapters/persistence/neo4j/query/cypher/domain_queries.py::build_simple_prerequisite_chain": (
        _PS_PREREQUISITE_ANALYSIS
    ),
    # --- PS: readiness and yes/no edge reads, no caller ---
    "core/services/ps/ps_intelligence_service.py::is_ready": _PS_READINESS,
    "core/services/ps/ps_intelligence_service.py::has_guidance": _PS_EXISTENCE_CHECKS,
    "core/services/ps/ps_intelligence_service.py::has_practice_opportunities": _PS_EXISTENCE_CHECKS,
    # --- PS: AI methods without a route (name-loaded through the facade, so registered by hand) ---
    "core/services/ps/ps_ai_service.py::search_by_semantic_query": _PS_AI_UNROUTED,
    "core/services/ps/ps_ai_service.py::suggest_step_applications": _PS_AI_UNROUTED,
    "core/services/ps/ps_ai_service.py::suggest_learning_sequence": _PS_AI_UNROUTED,
    "core/services/ps_service.py::search_by_semantic_query": _PS_AI_UNROUTED,
    "core/services/ps_service.py::suggest_step_applications": _PS_AI_UNROUTED,
    "core/services/ps_service.py::suggest_learning_sequence": _PS_AI_UNROUTED,
    # --- Search: priority scoring (no production path reaches it) ---
    "core/models/search/scoring.py::score_task": _PRIORITY_SCORING,
    "core/models/search/scoring.py::score_goal": _PRIORITY_SCORING,
    "core/models/search/scoring.py::score_habit": _PRIORITY_SCORING,
    "core/models/search/scoring.py::score_event": _PRIORITY_SCORING,
    "core/models/search/scoring.py::score_choice": _PRIORITY_SCORING,
    "core/models/search/scoring.py::score_principle": _PRIORITY_SCORING,
    "core/services/tasks/tasks_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/goals/goals_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/habits/habits_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/events/events_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/choices/choices_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/principles/principles_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/tasks_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/ps/ps_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/lp/lp_search_service.py::get_prioritized": _PRIORITY_SCORING,
    "core/services/ps/ps_search_service.py::get_standalone_steps": _PRIORITY_SCORING,
    # --- LP: reverse-lookup search lenses ---
    "core/services/lp/lp_search_service.py::get_aligned_with_goal": _LP_REVERSE_LOOKUP,
    "core/services/lp/lp_search_service.py::get_by_knowledge": _LP_REVERSE_LOOKUP,
    # --- LP: adaptive reads weighted by edge fields nothing writes ---
    "core/services/lp/lp_intelligence_service.py::find_learning_sequence": (_LP_ADAPTIVE_SEQUENCE),
    "core/services/lp/lp_intelligence_service.py::get_next_adaptive_step": (_LP_ADAPTIVE_NEXT_STEP),
    "core/services/lp/lp_intelligence_service.py::get_recommended_path_steps": (
        _LP_ADAPTIVE_RECOMMENDED
    ),
    "core/services/lp_service.py::find_learning_sequence": _LP_ADAPTIVE_SEQUENCE,
    "core/services/lp_service.py::get_next_adaptive_step": _LP_ADAPTIVE_NEXT_STEP,
    "core/services/lp_service.py::get_recommended_path_steps": _LP_ADAPTIVE_RECOMMENDED,
    # --- DSL: extraction preview lens (pipeline itself went live in ADR-069 PR-1) ---
    "core/services/dsl/activity_extractor.py::preview_extraction": _DSL_EXTRACTION_PREVIEW,
    # --- LifePath: word-action alignment lens ---
    "core/services/lifepath/lifepath_service.py::check_word_action_alignment": (
        _LIFEPATH_WORD_ACTION
    ),
    "core/services/lifepath/lifepath_types.py::biggest_gap": _LIFEPATH_WORD_ACTION,
    "core/services/lifepath/lifepath_types.py::get_gap_summary": _LIFEPATH_WORD_ACTION,
    # --- Reports: staged intelligence lenses ---
    "core/services/report/report_relationship_service.py::get_report_summary": (
        _REPORT_COMPLETION_STATS
    ),
    "core/services/report/report_relationship_service.py::get_learning_loop_chain": (
        _REPORT_EXERCISE_CHAIN
    ),
    # --- Sharing: the publish / unpublish writer (ADR-088 §4) ---
    # The one member of UnifiedSharingService with no caller; the ruling is
    # docs/roadmap/sharing-http-door.md.
    "core/services/sharing/unified_sharing_service.py::set_visibility": (
        _SHARING_VISIBILITY_LADDER
    ),
    # --- Reports: privacy-transparency surface ---
    "core/services/report/activity_report_service.py::get_privacy_summary": (_REPORT_PRIVACY_AUDIT),
    # --- Relationships: generic UserContext planning surface ---
    # get_blocked_for_user: no live caller after phantom-dispatch repair (keep PLANNED)
    "core/services/relationships/unified_relationship_service.py::get_blocked_for_user": (
        _RELATIONSHIPS_DAILY_PLANNING
    ),
    # --- Relationships: curriculum multi-hop hierarchy traversal ---
    "core/services/relationships/_ordered_relationships_mixin.py::get_hierarchical_children": (
        _RELATIONSHIPS_HIERARCHY
    ),
    # --- Relationships: generic relationship existence-check ---
    "core/services/relationships/unified_relationship_service.py::has_relationship": (
        _RELATIONSHIPS_EXISTS
    ),
    # --- Askesis: instance persistence/management surface ---
    "core/services/askesis/askesis_core_service.py::create_askesis": (_ASKESIS_INSTANCE_MANAGEMENT),
    "core/services/askesis/askesis_core_service.py::update_askesis": (_ASKESIS_INSTANCE_MANAGEMENT),
    "core/services/askesis/askesis_core_service.py::delete_askesis": (_ASKESIS_INSTANCE_MANAGEMENT),
    "core/services/askesis/askesis_core_service.py::list_user_instances": (
        _ASKESIS_INSTANCE_MANAGEMENT
    ),
    "core/services/askesis/askesis_core_service.py::record_conversation": (
        _ASKESIS_INSTANCE_MANAGEMENT
    ),
    # --- Askesis: citation-quality lenses ---
    "core/services/askesis_citation_service.py::get_well_supported_citations": (
        _ASKESIS_CITATION_QUALITY
    ),
    "core/services/askesis_citation_service.py::analyze_citation_quality": (
        _ASKESIS_CITATION_QUALITY
    ),
    # --- Askesis: context-orchestration surface ---
    # NOTE: find_relevant_from_user_context was PLANNED here alongside
    # load_askesis_context. Tier 6 (#725) extracted ContextRelevanceEngine and
    # turned the askesis_service method into a one-line delegator to
    # relevance_engine.find_relevant_from_user_context — the same-named call
    # name-collides with the facade method, so vulture stopped flagging it and
    # the marking went stale. The facade entry point is still genuinely unwired
    # (no route/intelligence surface reaches it; the live engine method has one
    # caller, that delegator), so it was removed per the stale convention. Wire
    # instance-aware intelligence routes + a "relevant knowledge for you"
    # recommendation to complete it (Mike ruled PLANNED 2026-06-13).
    "core/services/askesis_service.py::load_askesis_context": _ASKESIS_CONTEXT_ORCHESTRATION,
    # --- Campaign 18 (2026-06): standalone service staged capabilities ---
    "core/services/content_enrichment_service.py::process_audio": PlannedEntry(
        Readiness.DELAYED,
        "audio transcription pipeline staged — wire a /upload-audio route that "
        "accepts an audio file, calls process_audio, then routes the transcript "
        "through the UserEntry pipeline (ADR-054)",
        since=date(2026, 6, 17),
    ),
    "core/services/embeddings_service.py::calculate_similarity": PlannedEntry(
        Readiness.DELAYED,
        "cosine similarity utility with test coverage; no production caller yet — "
        "wire into a similarity-comparison route or search re-ranking when needed",
        since=date(2026, 6, 17),
    ),
    "core/services/embeddings_service.py::check_version_compatibility": PlannedEntry(
        Readiness.DELAYED,
        "per-node embedding-version diagnostic; lost its one production caller when "
        "get_or_create_embedding folded onto verify_fresh_embeddings (ADR-074 §8) — "
        "test-covered; wire into an admin embedding-health surface, or delete if "
        "check_embedding_versions.py-style batch queries stay the only diagnostic path",
        since=date(2026, 7, 2),
    ),
    "core/services/embeddings_service.py::get_or_create_embedding": PlannedEntry(
        Readiness.DELAYED,
        "embedding with idempotent caching on THE hash-based skip decision "
        "(verify_fresh_embeddings — version current + text-hash match, ADR-074 §8); "
        "test-covered but not wired in production — wire into bulk-embed or "
        "on-demand embed routes",
        since=date(2026, 6, 17),
    ),
    "core/services/zpd/zpd_service.py::get_proximal_ku_uids": PlannedEntry(
        Readiness.DELAYED,
        "lightweight ranked-proximal-Kus wrapper over assess_zone — the "
        "/explore/next-step/related fragment (its once-destined consumer) ended "
        "up on assess_zone directly because it also needs current_zone to filter "
        "engaged Kus out of the hint chips; this wrapper stays staged for a "
        "consumer that needs ONLY the ranked list",
        since=date(2026, 6, 17),
    ),
    "core/services/zpd/zpd_service.py::get_readiness_score": PlannedEntry(
        Readiness.DELAYED,
        "ZPD readiness score for a specific Ku — wire into the PS detail page "
        "or the prerequisite-checker surface when per-Ku readiness is needed",
        since=date(2026, 6, 17),
    ),
    "adapters/persistence/neo4j/zpd_snapshot_backend.py::get_latest_snapshot": PlannedEntry(
        Readiness.DELAYED,
        "the read of a user's one ZPD history (the latest snapshot's summary, which "
        "the event handler's save_snapshot keeps) — wire it with the first page that "
        "shows ZPD over time; it is on no port (ZPDSnapshotOperations declares only "
        "the write) and returns the raw row with driver temporals, so its consumer "
        "gets a port member and a typed row",
        since=date(2026, 11, 20),
        blocked_by="ZPD Snapshot History & Trend Analysis",
    ),
    # NOT registrable: core/services/askesis_service.py::analyze_user_state has
    # zero external callers (hand-verified 2026-07-10, PR 5 discovery-analytics
    # arc) but shares its name with the LIVE UserStateAnalyzer.analyze_user_state
    # it delegates to, so the name-based reference scan sees it as live — a
    # registry entry here would only fire planned-marking-stale. Staged, not
    # superseded (deletion-campaign protocol): it's the Askesis pre-answer
    # state-snapshot facade awaiting its pipeline consumer.
    # Restored from campaign-18 deletion — test-covered, no production caller
    # (find_similar_to_node graduated 2026-07-10: consumed by find_related_concepts
    # → the /explore/{ku,ps}/{uid}/related "Related concepts" fragments)
    "core/services/neo4j_vector_search_service.py::find_cross_domain_similar": PlannedEntry(
        Readiness.DELAYED,
        "cross-domain vector similarity across multiple labels in one call; "
        "integration test coverage in test_vector_search.py + test_embedding_fixtures_usage.py; "
        "wire into a cross-domain search route when the multi-domain surface lands",
        since=date(2026, 6, 17),
    ),
    "core/services/neo4j_vector_search_service.py::find_similar_by_text_with_metrics": PlannedEntry(
        Readiness.DELAYED,
        "find_similar_by_text wrapper that captures SearchMetrics; full integration "
        "test coverage in test_search_metrics_tracking.py; wire when metrics "
        "collection is needed on the vector search path",
        since=date(2026, 6, 17),
    ),
    # Restored — test-covered, no production caller (same pattern as vector search above)
    "core/services/base_service.py::ensure_backend_available": PlannedEntry(
        Readiness.DELAYED,
        "backend health-check method; unit test coverage in "
        "tests/unit/test_base_service.py::TestInfrastructure; no production "
        "call site yet — wire into a /health route or startup check",
        since=date(2026, 6, 17),
    ),
    "core/services/ingestion/ingestion_history.py::get_total_count": PlannedEntry(
        Readiness.DELAYED,
        "count query for ingestion history entries; unit test coverage in "
        "tests/unit/test_ingestion_history.py; no production caller yet — "
        "wire into the ingestion admin dashboard or a /status route",
        since=date(2026, 6, 17),
    ),
    # --- SEL journey: HTMX fragments with no page that loads them (ruled staged) ---
    # Route-reachable, so no liveness tool sees them; the entry is the register of
    # their consumer-less state. `ui/patterns/curriculum_adaptive.py` lives through
    # these two importers.
    "adapters/inbound/path_steps_api.py::get_step_journey_html": _SEL_JOURNEY_FRAGMENT,
    "adapters/inbound/path_steps_api.py::get_curriculum_html": _SEL_JOURNEY_FRAGMENT,
    # --- Embedded forms: the PathStep page's forms section, loaded by nothing (ruled staged) ---
    # Same shape as the SEL fragments: route-reachable, so no liveness tool sees them.
    # `ui/learning_loop/embedded_forms.py` lives through these two; the record is
    # docs/roadmap/embedded-forms-fragment-staged.md.
    "adapters/inbound/learning_loop_routes.py::get_ps_embedded_forms": _EMBEDDED_FORMS_FRAGMENT,
    "adapters/inbound/learning_loop_routes.py::submit_embedded_form": _EMBEDDED_FORMS_FRAGMENT,
    # --- Activity whole-set counts ---
    "core/services/tasks/tasks_core_service.py::get_stats_for_user": _ACTIVITY_STATS_FOR_USER,
    "core/services/goals/goals_core_service.py::get_stats_for_user": _ACTIVITY_STATS_FOR_USER,
    "core/services/habits/habits_core_service.py::get_stats_for_user": _ACTIVITY_STATS_FOR_USER,
    "core/services/events/events_core_service.py::get_stats_for_user": _ACTIVITY_STATS_FOR_USER,
    "core/services/choices/choices_core_service.py::get_stats_for_user": (_ACTIVITY_STATS_FOR_USER),
    "core/services/principles/principles_core_service.py::get_stats_for_user": (
        _ACTIVITY_STATS_FOR_USER
    ),
    # --- Lateral relationships: derived cousins ---
    "core/services/lateral_relationships/lateral_relationship_service.py::get_cousins": (
        _LATERAL_COUSINS
    ),
    "adapters/persistence/neo4j/backends/collab_backends.py::get_cousins": _LATERAL_COUSINS,
    # --- ORGANIZES cycle guard: written, never called (ruled staged) ---
    # The vault sync is the only ORGANIZES writer (``moc: true`` body links and the
    # ``organizes:`` frontmatter field); both MERGE unguarded, so the graph can cycle.
    "adapters/persistence/neo4j/_organizes_mixin.py::check_organizes_cycle": PlannedEntry(
        Readiness.DELAYED,
        "cycle probe for a would-be parent→child ORGANIZES edge; its Cypher is "
        "correct for paths of length >= 1 but misses a self-loop (parent == child) "
        "— wire it into the vault sync, the only ORGANIZES writer (the MOC body-link "
        "batch UNWIND in ingestion_write_backend and the organizes: frontmatter edge "
        "writer), once it is ruled what a refused edge does there (a sync error "
        "naming the file vs. a skipped edge)",
        since=date(2026, 9, 22),
    ),
    # --- UserEntry transcript search: declared and built, never called (ruled staged) ---
    "adapters/persistence/neo4j/_user_entry_crud_mixin.py::search_entry_content": PlannedEntry(
        Readiness.DELAYED,
        "case-insensitive substring search over one user's entries' processed_content "
        "(the transcript or enriched text) — the domain's text search reads that field "
        "among four, so this waits on a door that searches the transcript alone; it "
        "answers the UserEntry models",
        since=date(2026, 12, 15),
    ),
    # --- Following another user: the reads, with no writer (ruled staged) ---
    # Below core/services, so no liveness tool sees them; the entries are the register.
    "adapters/persistence/neo4j/user_relationship_backend.py::get_following": _USER_FOLLOWS,
    "adapters/persistence/neo4j/user_relationship_backend.py::get_followers": _USER_FOLLOWS,
    "adapters/persistence/neo4j/user_relationship_backend.py::is_following": _USER_FOLLOWS,
    "adapters/persistence/neo4j/user_relationship_backend.py::get_social_stats": _USER_FOLLOWS,
    "adapters/persistence/neo4j/user_relationship_backend.py::get_user_summary": _USER_FOLLOWS,
}

# Prompt templates staged with no render site (ADR-082 D4): committed .md
# floors in core/prompts/templates/ registered in PROMPT_REGISTRY but not yet
# rendered by any production code. Keyed by template id (filename stem). Same
# PLANNED semantics as events/methods: the backlog itself never fails --check;
# a stale marking is a WARNING and does — but only the provable one (file gone).
# A render-site match is receiver-blind, so it reports as masked, not stale.
PLANNED_TEMPLATES: dict[str, PlannedEntry] = {
    "askesis_ku_bridge": PlannedEntry(
        Readiness.DELAYED,
        "Ku-bridge turn staged — first wiring candidate: aligns with "
        "citation-as-core (referencing a Ku from Askesis chat); wire when the "
        "Ku-bridge turn lands (ADR-082 D4, Mike ruled PLANNED 2026-07-23)",
        since=date(2026, 7, 23),
    ),
    "askesis_journal_reflection": PlannedEntry(
        Readiness.DELAYED,
        "journal-reflection turn staged — only ever wired via the je_pro/"
        "UserEntry shared-entry doorway (deliberately shared entries, never "
        "discussions — the ADR-073 wall is absolute); wire there or delete "
        "(ADR-082 D4, Mike ruled PLANNED 2026-07-23)",
        since=date(2026, 7, 23),
    ),
    "askesis_scaffold_entry": PlannedEntry(
        Readiness.DELAYED,
        "scaffolded-entry turn staged — re-evaluate at the Askesis "
        "alternative-modes discussion (ADR-082 D4, Mike ruled PLANNED 2026-07-23)",
        since=date(2026, 7, 23),
    ),
    "askesis_socratic_turn": PlannedEntry(
        Readiness.DELAYED,
        "Socratic-turn template staged — re-evaluate at the Askesis "
        "alternative-modes discussion (ADR-082 D4, Mike ruled PLANNED 2026-07-23)",
        since=date(2026, 7, 23),
    ),
}

TEMPLATES_DIR_REL = "core/prompts/templates"

# The two dict literals the embedding-map tier reads by AST (never imported —
# the events package is not loaded at lint time). Both are keyed by
# ``EntityType.<MEMBER>`` and nothing else; that shape is the contract
# ``read_entity_type_keys`` enforces.
EMBEDDING_MAPS_REL = "core/utils/embedding_text_builder.py"
EMBEDDING_MAPS_NAME = "EMBEDDING_FIELD_MAPS"
EMBEDDING_EVENTS_REL = "core/events/embedding_publisher.py"
EMBEDDING_EVENTS_NAME = "EMBEDDING_EVENT_TYPES"

# What completes ANY hollow embedding map — the ADR-074 write-side quartet.
# Shared by every entry below so the completion recipe has one copy.
_EMBEDDING_QUARTET = (
    "completing it is the ADR-074 quartet: an *EmbeddingRequested event class, "
    "an EMBEDDING_EVENT_TYPES + EMBEDDING_NODE_LABELS entry, a post-persist "
    "publish through publish_embedding_requested in the writer, and the worker "
    "subscription"
)
_REPORT_EMBEDDING = PlannedEntry(
    Readiness.DELAYED,
    "report-tier field map with no event class — nothing builds text for it "
    f"today; {_EMBEDDING_QUARTET}, once the report-search want fires (ruled "
    "keep-and-register 2026-08-29)",
    since=date(2026, 8, 29),
    blocked_by="EntryReport / ActivityReport Search",
)
_FORMS_EMBEDDING = PlannedEntry(
    Readiness.DELAYED,
    "forms field map with no event class — FormSubmission.processed_content is "
    "flattened 'for search/embedding' but no consumer wants form content in "
    "semantic search and none is scheduled (no deferred-work section: this "
    f"reason is the one copy of the why); {_EMBEDDING_QUARTET} (ruled "
    "keep-and-register 2026-08-29)",
    since=date(2026, 8, 29),
)

# EntityType MEMBER NAME → entry, for an EMBEDDING_FIELD_MAPS entry whose type
# has no event class in EMBEDDING_EVENT_TYPES. Such a map is HOLLOW: it declares
# what would be embedded, and nothing builds text for it (ADR-074's only
# producers key on the event map). The hollow set is derived at run time from
# the two dict literals; this registry ANNOTATES it, never copies it — so a
# hollow map with no entry here is a WARNING (an accident or abandoned work,
# and the two are indistinguishable without a registration), a registered key
# whose map is gone is stale (WARNING), and a registered key whose type gained
# an event class is masked (INFO — an event class is not a producer; RESOURCE
# is in the event map and its only producer is vault ingestion). ``since`` is
# the 2026-08-29 ruling for all four: before it no decision existed, which is
# exactly why they were indistinguishable from accidents.
PLANNED_EMBEDDING_MAPS: dict[str, PlannedEntry] = {
    "ENTRY_REPORT": _REPORT_EMBEDDING,
    "ACTIVITY_REPORT": _REPORT_EMBEDDING,
    "FORM_TEMPLATE": _FORMS_EMBEDDING,
    "FORM_SUBMISSION": _FORMS_EMBEDDING,
}

# Method findings are scoped to the service layer; the rest of the tree is
# covered by the standalone vulture run at --min-confidence 90.
METHOD_SCOPE = "core/services/"


class BloatSeverity(Enum):
    """Finding tiers. Only WARNING can ever fail a --check run."""

    # structurally dead, a stale PLANNED marking, a dangling blocked_by, or an
    # unregistered hollow embedding map
    WARNING = "warning"
    UNVERIFIED = "unverified"  # constructed somewhere; publication untraceable
    INFO = "info"  # live but noteworthy (e.g. published, never subscribed)
    PLANNED = "planned"  # unwired by intent — a completion to-do, not bloat


@dataclass
class Finding:
    """One bloat finding."""

    kind: str  # e.g. "event-never-published"
    severity: BloatSeverity
    subject: str  # e.g. event class name
    file: str
    line: int
    detail: str
    annotations: list[str] = field(default_factory=list)
    # The registry entry's Readiness on every finding ABOUT a PLANNED entry —
    # awaiting-wiring, masked, stale, ready-aging — so --ready can show a READY
    # entry in whatever state the run found it. None for everything else.
    # Readiness is a third axis on Finding, not a kind: the printers bucket by
    # severity and special-case the planned-marking kinds by name.
    readiness: Readiness | None = None

    def __post_init__(self) -> None:
        # The PLANNED block is grouped by readiness; a PLANNED finding without
        # one would print nowhere. Fail-fast on the tool itself.
        if self.severity is BloatSeverity.PLANNED and self.readiness is None:
            raise ValueError(f"PLANNED finding for {self.subject!r} carries no readiness")

    def to_json(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "severity": self.severity.value,
            "subject": self.subject,
            "file": self.file,
            "line": self.line,
            "detail": self.detail,
            "annotations": self.annotations,
            "readiness": self.readiness.value if self.readiness else None,
        }


@dataclass
class Site:
    """A source location."""

    file: str
    line: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}"


def _blocker_note(entry: PlannedEntry) -> list[str]:
    """The ``blocked by:`` annotation for every finding that IS an entry's row.

    Display only — the pointer is VERIFIED by ``audit_blocked_by``. Attached at
    each row-construction site (awaiting-wiring, masked and stale, in every
    tier) rather than in the still-staged helper, so a masked or stale row
    still names where the why lives (Codex P2, PR #1191). The beside-findings
    do not carry it: ``planned-ready-aging`` repeats its row, and
    ``planned-blocker-missing`` quotes the pointer in its detail.
    """
    if entry.blocked_by is None:
        return []
    return [f"blocked by: deferred-work.md § {entry.blocked_by}"]


def _with_ready_aging(entry: PlannedEntry, awaiting: Finding) -> list[Finding]:
    """The finding(s) for one still-staged PLANNED entry.

    ``awaiting`` is the tier's ``*-awaiting-wiring`` finding, carried through
    unchanged. A READY entry staged for more than READY_AGING_DAYS gets a
    second, INFO ``planned-ready-aging`` finding BESIDE it — same subject,
    file and line — never instead of it: the age is a fact about the entry,
    not a different state of its subject, and it can never gate (nothing
    about "still staged" is a fact the over-approximating engines verify).
    """
    findings = [awaiting]
    if entry.readiness is Readiness.READY:
        age = (date.today() - entry.since).days
        if age > READY_AGING_DAYS:
            findings.append(
                Finding(
                    kind="planned-ready-aging",
                    severity=BloatSeverity.INFO,
                    subject=awaiting.subject,
                    file=awaiting.file,
                    line=awaiting.line,
                    detail=(
                        f"READY for {age} days (staged {entry.since.isoformat()}) — "
                        f"past the {READY_AGING_DAYS}-day quarterly-review window; "
                        "wire it or delete the entry"
                    ),
                    readiness=Readiness.READY,
                )
            )
    return findings


def normalize_heading(text: str) -> str:
    """The core text of a deferred-work.md heading — the form ``blocked_by`` is compared in.

    Applied to BOTH sides (the file's headings and the registries' pointers),
    so a pointer may be written with or without the decoration. Three steps —
    the only inference in the anchor check, and the convention every existing
    code citation already uses (``core/constants.py`` cites "§ Label-Generic
    Vector Rung Has No Index for Most Domains" by its core text; a backticked
    heading such as "Event Attendance Wiring (`ATTENDS`) — Staged Build" is
    cited without the backticks):

    1. strip backticks;
    2. drop ONE trailing parenthetical — the ``(REGISTERED 2026-08-28 — ruled
       keep-staged)`` status suffix. It is the LAST balanced group only: an
       earlier parenthetical inside the core text stays ("Event Attendance
       Wiring (ATTENDS) — Staged Build"), nesting inside the trailing group is
       dropped with it ("… (D1(b) follow-on)" → "…"), and an unbalanced
       trailing ')' drops nothing;
    3. collapse whitespace.
    """
    stripped = text.replace("`", "").rstrip()
    if stripped.endswith(")"):
        depth = 0
        for index in range(len(stripped) - 1, -1, -1):
            if stripped[index] == ")":
                depth += 1
            elif stripped[index] == "(":
                depth -= 1
                if depth == 0:
                    stripped = stripped[:index]
                    break
    return " ".join(stripped.split())


def load_deferred_work_headings(path: Path) -> frozenset[str]:
    """The normalized ``## `` / ``### `` headings of deferred-work.md — the anchor set.

    A markdown read, not source analysis: the module's AST-only rule is about
    Python, and this file is prose. Read ONCE per run in main() and handed to
    every tier's ``audit_blocked_by``. A missing file ABORTS the run — the check
    cannot report "no dangling pointers" over a file it never read (fail-fast
    applied to the tool itself; never zero findings by default).
    """
    if not path.is_file():
        raise FileNotFoundError(
            f"blocked_by anchor file missing: {path} — the pointer check cannot run without it"
        )
    headings: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## ") or line.startswith("### "):
            headings.add(normalize_heading(line.split(" ", 1)[1]))
    return frozenset(headings)


def _planned_subject_site(tier: str, key: str) -> tuple[str, str]:
    """(subject, file) for a registry key — each tier's stale-finding convention."""
    if tier == "PLANNED_EVENTS":
        return key, "core/events/"
    if tier == "PLANNED_METHODS":
        rel, _, name = key.rpartition("::")
        return name, rel
    if tier == "PLANNED_TEMPLATES":
        return key, f"{TEMPLATES_DIR_REL}/{key}.md"
    if tier == "PLANNED_EMBEDDING_MAPS":
        return key, EMBEDDING_MAPS_REL
    raise ValueError(f"unknown PLANNED tier {tier!r} — teach _planned_subject_site its key shape")


def audit_blocked_by(
    tier: str, registry: dict[str, PlannedEntry], headings: frozenset[str]
) -> list[Finding]:
    """The ``blocked_by`` anchor check for one registry — WARNING, fails --check.

    ONE predicate and nothing else: the pointer's normalized text is not in
    ``headings``. Absence is the only fact — no fuzzy match, no "did you
    mean"; a heading that moved to ``done/`` (its trigger fired) and a mistyped
    pointer are the same finding, and the fix is the entry's, not the
    tool's. Runs over the WHOLE registry, beside the tier's analysis, never
    inside the still-staged helper: a pointer at nothing is a lie whatever
    state the run found the subject in.
    """
    results: list[Finding] = []
    for key, entry in sorted(registry.items()):
        if entry.blocked_by is None or normalize_heading(entry.blocked_by) in headings:
            continue
        subject, file = _planned_subject_site(tier, key)
        results.append(
            Finding(
                kind="planned-blocker-missing",
                severity=BloatSeverity.WARNING,
                subject=subject,
                file=file,
                line=0,
                detail=(
                    f"blocked_by points at nothing — {entry.blocked_by!r} is not a "
                    "## / ### heading of docs/roadmap/deferred-work.md (compared by core "
                    "text: backticks stripped, one trailing parenthetical dropped, "
                    "whitespace collapsed); the section was renamed, moved to done/, or "
                    "the pointer is mistyped — fix the pointer, or act on the entry if "
                    "its blocker has resolved"
                ),
                readiness=entry.readiness,
            )
        )
    return results


# ============================================================================
# Parsed codebase — every file parsed exactly once, shared by all analyses
# ============================================================================


def measure_vulture_blind_spot(
    codebase: ParsedCodebase, used_names: frozenset[str], scope: str = METHOD_SCOPE
) -> tuple[int, int]:
    """
    Size the blind spot this detector declares but long left unquantified.

    Vulture marks a method used when ANY same-named attribute is loaded anywhere, so a
    method whose name is in ``used_names`` cannot be reported dead no matter which class
    defines it. That set IS the suppressor, so exposure is measured from it directly.

    An earlier cut of this counted *duplicate definitions* instead — names defined on 2+
    classes — and it was wrong in both directions (Codex, PR #876): 268 duplicate-defined
    methods are never loaded as an attribute at all, so vulture can still report them,
    while 2013 uniquely-defined methods ARE name-loaded and were omitted entirely. A proxy
    for a mechanism you already have on hand is just a second thing to get wrong; the
    corrected figure is also the larger one.

    Counted over ``scope`` — ``core/services/`` by default, because that is what
    ``analyze_methods`` reports on: it discards every candidate outside METHOD_SCOPE, so a
    corpus-wide percentage would annotate the method report with a number about a
    different population (Codex, PR #876). ``used_names`` stays global, since the
    suppressor is: an attribute load anywhere hides a method here.

    Returns (methods_vulture_cannot_report, total_methods_in_scope).
    """
    total = 0
    invisible = 0
    for path, tree in codebase.production.items():
        if not str(path.relative_to(codebase.root)).startswith(scope):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef) and not (
                    item.name.startswith("__")
                ):
                    total += 1
                    if item.name in used_names:
                        invisible += 1
    return invisible, total


class ParsedCodebase:
    """File discovery + one-shot ast.parse cache.

    Syntax errors are collected and REPORTED — never silently skipped. A file
    the analysis cannot see is a hole in every liveness claim.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.production: dict[Path, ast.Module] = {}
        self.tests: dict[Path, ast.Module] = {}
        self.syntax_errors: list[str] = []

    def load(self) -> None:
        for path in self._discover(FIRST_PARTY_ROOTS):
            self._parse_into(path, self.production)
        for path in self._discover(["tests"]):
            self._parse_into(path, self.tests)

    def _discover(self, roots: list[str]) -> list[Path]:
        files: list[Path] = []
        for root_name in roots:
            target = self.root / root_name
            if target.is_file() and target.suffix == ".py":
                files.append(target)
            elif target.is_dir():
                files.extend(
                    path
                    for path in sorted(target.rglob("*.py"))
                    if not EXCLUDED_PARTS.intersection(path.parts)
                )
        return files

    def _parse_into(self, path: Path, cache: dict[Path, ast.Module]) -> None:
        try:
            cache[path] = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            self.syntax_errors.append(f"{self.rel(path)}: {exc.msg} (line {exc.lineno})")
        except (OSError, UnicodeDecodeError) as exc:
            self.syntax_errors.append(f"{self.rel(path)}: unreadable ({exc})")

    def rel(self, path: Path) -> str:
        return str(path.relative_to(self.root))


# ============================================================================
# Event universe — transitive inheritance closure from BaseEvent
# ============================================================================


def _base_name(node: ast.expr) -> str | None:
    """Resolve a class base expression to its terminal name."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _activity_plural_slug(node: ast.expr) -> str | None:
    """``EntityType.TASK`` → ``"tasks"``; None for any other expression."""
    if not (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "EntityType"
    ):
        return None
    member = EntityType.__members__.get(node.attr)
    return member.plural_slug() if member is not None and member.is_activity() else None


class EventUniverse:
    """All event classes in core/events/, closed transitively over BaseEvent.

    Catches indirect subclasses (e.g. TaskEmbeddingRequested(EmbeddingRequested))
    that a direct-base check misses. Builds a descendants map so an intermediate
    base counts as publish-live when any descendant is published.
    """

    def __init__(self, codebase: ParsedCodebase) -> None:
        self.codebase = codebase
        self.classes: dict[str, Site] = {}  # event class -> definition site
        self.descendants: dict[str, set[str]] = defaultdict(set)

    def build(self) -> None:
        bases: dict[str, list[str]] = {}
        sites: dict[str, Site] = {}
        for path, tree in self.codebase.production.items():
            if EVENTS_PACKAGE not in path.parents:
                continue
            rel = self.codebase.rel(path)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    names = [b for b in map(_base_name, node.bases) if b]
                    bases[node.name] = names
                    sites[node.name] = Site(rel, node.lineno)

        # Fixpoint closure from BaseEvent.
        universe = {EVENT_ROOT_BASE}
        changed = True
        while changed:
            changed = False
            for cls, cls_bases in bases.items():
                if cls not in universe and universe.intersection(cls_bases):
                    universe.add(cls)
                    changed = True

        for cls in universe - {EVENT_ROOT_BASE}:
            self.classes[cls] = sites[cls]

        # Direct-child edges -> transitive descendants.
        children: dict[str, set[str]] = defaultdict(set)
        for cls in self.classes:
            for base in bases.get(cls, []):
                if base in self.classes:
                    children[base].add(cls)
        for cls in self.classes:
            stack = list(children[cls])
            while stack:
                child = stack.pop()
                if child not in self.descendants[cls]:
                    self.descendants[cls].add(child)
                    stack.extend(children[child])

    def __contains__(self, name: str) -> bool:
        return name in self.classes

    def registry_size(self) -> int | None:
        """Entry count of EVENT_REGISTRY in core/events/__init__.py (AST, no import).

        Self-diagnostic cross-check against a HAND-WRITTEN registry. Since
        2026-08-17 the registry is derived by comprehension from the ClassVar
        ``event_type`` on each class, so there is no literal to count and this
        returns None — which is the healthy state, not a failure. A number
        coming back means someone re-introduced a hand-maintained literal, and
        it should be compared against the universe count beside it.

        Completeness is now a contract, not a report:
        tests/unit/test_event_registry_derivation.py.
        """
        init_path = EVENTS_PACKAGE / "__init__.py"
        tree = self.codebase.production.get(init_path)
        if tree is None:
            return None
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "EVENT_REGISTRY"
                and isinstance(node.value, ast.Dict)
            ):
                return len(node.value.keys)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if "EVENT_REGISTRY" in targets:
                    return len(node.value.keys)
        return None


# ============================================================================
# Publication / construction / subscription collectors (pure AST)
# ============================================================================


@dataclass
class EventUsage:
    """Aggregated event usage across the production tree (tests kept apart)."""

    published: dict[str, list[Site]] = field(default_factory=lambda: defaultdict(list))
    constructed: dict[str, list[Site]] = field(default_factory=lambda: defaultdict(list))
    subscribed: dict[str, list[Site]] = field(default_factory=lambda: defaultdict(list))
    test_published: dict[str, list[Site]] = field(default_factory=lambda: defaultdict(list))
    test_constructed: dict[str, list[Site]] = field(default_factory=lambda: defaultdict(list))
    unresolved_publishes: list[Site] = field(default_factory=list)
    unresolved_subscribes: list[Site] = field(default_factory=list)


@dataclass(frozen=True)
class PublishWrapper:
    """A function/method that publishes one of its own parameters.

    ``caller_index`` is the event argument's position as seen by callers
    (``self``/``cls`` already stripped); ``param_name`` resolves keyword calls.
    """

    caller_index: int
    param_name: str


class PublishWrapperInference:
    """Infers publish-wrapper functions structurally, to a fixpoint.

    A def whose body publishes one of its OWN parameters (via a primitive
    ``publish_async``/``publish`` or an already-known wrapper) is itself a
    wrapper — e.g. ``publish_event`` (core/events/__init__.py),
    ``group_service._publish_event``, ``BaseAIService._publish_event``.
    Applied globally by name: marking events live is the safe direction.
    Interior publish sites of recognized wrappers (the parameter pass-through)
    are accounted for at call sites and excluded from the unresolved count.
    """

    # Bus methods (Attribute calls only — bare publish()/publish_async() names
    # would be ambiguous) and the canonical helper (Name or Attribute; its
    # signature publish_event(event_bus, event, logger) is the documented
    # contract at core/events/__init__.py).
    PRIMITIVES: ClassVar[dict[str, int]] = {"publish_async": 0, "publish": 0}
    CANONICAL_HELPERS: ClassVar[dict[str, int]] = {"publish_event": 1}

    def __init__(self, codebase: ParsedCodebase) -> None:
        self.codebase = codebase
        self.wrappers: dict[str, set[PublishWrapper]] = defaultdict(set)
        self.interior_sites: set[tuple[str, int]] = set()  # (file, line) to skip

    def infer(self) -> None:
        defs: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
        for path, tree in self.codebase.production.items():
            rel = self.codebase.rel(path)
            defs.extend(
                (rel, node)
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            )

        changed = True
        while changed:
            changed = False
            for rel, fn in defs:
                if self._try_promote(rel, fn):
                    changed = True

    def event_arg_candidates(self, call: ast.Call) -> tuple[list[ast.expr], bool]:
        """(candidate event arguments, is publish-shaped) for a call node.

        A wrapper name can carry several inferred signatures (two different
        ``_publish_event`` defs exist); every signature's argument is a
        candidate and the caller records whichever resolves to an event class.
        """
        name = _base_name(call.func)
        if name in self.PRIMITIVES and isinstance(call.func, ast.Attribute):
            arg = _call_arg(call, self.PRIMITIVES[name], "event")
            return ([arg] if arg is not None else []), True
        if name in self.CANONICAL_HELPERS:
            arg = _call_arg(call, self.CANONICAL_HELPERS[name], "event")
            return ([arg] if arg is not None else []), True
        if name in self.wrappers:
            candidates = []
            for wrapper in sorted(self.wrappers[name], key=lambda w: w.caller_index):
                arg = _call_arg(call, wrapper.caller_index, wrapper.param_name)
                if arg is not None:
                    candidates.append(arg)
            return candidates, True
        return [], False

    def _try_promote(self, rel: str, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        params = [a.arg for a in fn.args.args]
        promoted = False
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            candidates, is_publish = self.event_arg_candidates(node)
            if not is_publish:
                continue
            for arg in candidates:
                if not isinstance(arg, ast.Name) or arg.id not in params:
                    continue
                self.interior_sites.add((rel, node.lineno))
                index = params.index(arg.id)
                if params and params[0] in ("self", "cls"):
                    index -= 1
                if index < 0:
                    continue
                wrapper = PublishWrapper(index, arg.id)
                # Dedup on the full (index, param) signature — two defs sharing
                # a name may put the event at different positions.
                if wrapper not in self.wrappers[fn.name]:
                    self.wrappers[fn.name].add(wrapper)
                    promoted = True
        return promoted


def _call_arg(node: ast.Call, position: int, keyword: str) -> ast.expr | None:
    for kw in node.keywords:
        if kw.arg == keyword:
            return kw.value
    if len(node.args) > position:
        return node.args[position]
    return None


class EventUsageCollector:
    """Collects publish / construct / subscribe sites for the event universe.

    Resolution rules (all structural, all file-scoped):
    - Import aliases: ``from core.events.x import TaskCompleted as TC`` makes
      ``TC`` resolve to ``TaskCompleted`` within that file.
    - Variables: ``x = EventClass(...)`` anywhere in a file lets a later
      ``publish_*(x)`` in the same file resolve — over-approximation, safe ONLY
      for suppressing a dead-event accusation. It must never gate anything: a
      different ``x`` published elsewhere in the file resolves here too, which
      is why "now published" is masked, not stale (Codex P2, PR #1188).
    - Class registries: ``REG = {...: EventClass, ...}`` (dict literal whose
      values are event classes) followed by ``cls = REG.get(...)`` /
      ``cls = REG[...]`` and a published ``cls(...)`` resolves to EVERY class
      in the registry — the embedding_publisher chokepoint pattern; same
      over-approximation as the variable rule, and the same restriction: one
      published sibling marks every class in the registry published.
    - Publish wrappers: see PublishWrapperInference.
    Cross-FILE event flow is never traced — it surfaces as an unresolved
    publish site plus the UNVERIFIED construction tier.
    """

    def __init__(self, universe: EventUniverse, codebase: ParsedCodebase) -> None:
        self.universe = universe
        self.codebase = codebase
        self.usage = EventUsage()
        self.wrappers = PublishWrapperInference(codebase)

    def collect(self) -> EventUsage:
        self.wrappers.infer()
        for path, tree in self.codebase.production.items():
            self._collect_file(self.codebase.rel(path), tree, is_test=False)
        for path, tree in self.codebase.tests.items():
            self._collect_file(self.codebase.rel(path), tree, is_test=True)
        return self.usage

    # -- per-file ------------------------------------------------------------

    def _collect_file(self, rel: str, tree: ast.Module, is_test: bool) -> None:
        aliases = self._file_alias_map(tree)
        var_events = self._file_event_var_index(tree, aliases)
        var_lists = self._file_event_list_index(tree, aliases)
        in_events_pkg = rel.startswith("core/events/")

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            site = Site(rel, node.lineno)

            # Constructions: EventClass(...) anywhere. Definitions inside
            # core/events/ are the class statements, not constructions, so the
            # package itself still counts (it rarely constructs its own events).
            ctor = self._ctor_class(node, aliases)
            if ctor is not None and not in_events_pkg:
                target = self.usage.test_constructed if is_test else self.usage.constructed
                target[ctor].append(site)

            candidates, is_publish = self.wrappers.event_arg_candidates(node)
            if is_publish:
                if (rel, node.lineno) in self.wrappers.interior_sites:
                    continue  # parameter pass-through, accounted at call sites
                self._record_publish(node, candidates, var_events, aliases, site, is_test)
            elif (
                _base_name(node.func) == "subscribe"
                and isinstance(node.func, ast.Attribute)
                and not is_test
            ):
                self._record_subscribe(node, var_lists, aliases, site)

    # -- name resolution -------------------------------------------------------

    def _file_alias_map(self, tree: ast.Module) -> dict[str, str]:
        """Import-alias -> canonical event class name, for one file."""
        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.asname and alias.name in self.universe:
                        aliases[alias.asname] = alias.name
        return aliases

    def _resolve(self, name: str | None, aliases: dict[str, str]) -> str | None:
        if name is None:
            return None
        if name in self.universe:
            return name
        return aliases.get(name)

    def _ctor_class(self, node: ast.expr, aliases: dict[str, str]) -> str | None:
        if isinstance(node, ast.Call):
            return self._resolve(_base_name(node.func), aliases)
        return None

    # -- variable indices (file-scoped, safe over-approximation) --------------

    def _file_event_var_index(
        self, tree: ast.Module, aliases: dict[str, str]
    ) -> dict[str, set[str]]:
        """var name -> event classes assigned to it.

        Covers ``x = EventClass(...)`` and the class-registry pattern:
        ``REG = {...: EventClass, ...}`` then ``cls = REG.get(...)`` /
        ``cls = REG[...]`` maps ``cls`` to every class in the registry
        (embedding_publisher chokepoint — safe over-approximation, it can
        only suppress a dead-event accusation).
        """
        index: dict[str, set[str]] = defaultdict(set)
        registries: dict[str, set[str]] = defaultdict(set)

        for node in ast.walk(tree):
            value = None
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                value, targets = node.value, node.targets
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                value, targets = node.value, [node.target]
            if value is None:
                continue

            if isinstance(value, ast.Dict):
                classes = {
                    resolved
                    for v in value.values
                    if isinstance(v, ast.Name)
                    and (resolved := self._resolve(v.id, aliases)) is not None
                }
                if classes:
                    for target in targets:
                        if isinstance(target, ast.Name):
                            registries[target.id].update(classes)
                continue

            cls = self._ctor_class(value, aliases)
            if cls is None:
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    index[target.id].add(cls)

        # Second pass so lookups resolve regardless of statement order.
        for node in ast.walk(tree):
            value = None
            targets = []
            if isinstance(node, ast.Assign):
                value, targets = node.value, node.targets
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                value, targets = node.value, [node.target]
            if value is None:
                continue
            reg_classes = self._registry_lookup_classes(value, registries)
            if not reg_classes:
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    index[target.id].update(reg_classes)

        return index

    @staticmethod
    def _registry_lookup_classes(value: ast.expr, registries: dict[str, set[str]]) -> set[str]:
        """Classes for ``REG.get(...)`` / ``REG[...]`` lookups on a known registry."""
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and value.func.attr == "get"
            and isinstance(value.func.value, ast.Name)
        ):
            return registries.get(value.func.value.id, set())
        if isinstance(value, ast.Subscript) and isinstance(value.value, ast.Name):
            return registries.get(value.value.id, set())
        return set()

    def _file_event_list_index(
        self, tree: ast.Module, aliases: dict[str, str]
    ) -> dict[str, set[str]]:
        """var name -> event classes, for subscribe-loop resolution.

        Covers ``events = [TaskCreated, ...]`` and ``for ev in events:`` /
        ``for ev in [TaskCreated, ...]:`` (services_bootstrap/_event_wiring.py).
        """
        index: dict[str, set[str]] = defaultdict(set)
        list_vars: dict[str, set[str]] = defaultdict(set)

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.List):
                classes = self._event_names_in_list(node.value, aliases)
                if classes:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            list_vars[target.id].update(classes)

        for node in ast.walk(tree):
            if not isinstance(node, (ast.For, ast.AsyncFor)):
                continue
            if not isinstance(node.target, ast.Name):
                continue
            loop_classes: set[str] = set()
            if isinstance(node.iter, ast.List):
                loop_classes = self._event_names_in_list(node.iter, aliases)
            elif isinstance(node.iter, ast.Name):
                loop_classes = list_vars.get(node.iter.id, set())
            if loop_classes:
                index[node.target.id].update(loop_classes)

        return index

    def _event_names_in_list(self, node: ast.List, aliases: dict[str, str]) -> set[str]:
        resolved = (
            self._resolve(elt.id, aliases) for elt in node.elts if isinstance(elt, ast.Name)
        )
        return {name for name in resolved if name is not None}

    # -- recording -----------------------------------------------------------

    def _record_publish(
        self,
        call: ast.Call,
        candidates: list[ast.expr],
        var_events: dict[str, set[str]],
        aliases: dict[str, str],
        site: Site,
        is_test: bool,
    ) -> None:
        published = self.usage.test_published if is_test else self.usage.published
        # Bare .publish() exists on non-event objects; only its resolvable
        # calls count, and it never lands in the unresolved tally (noise).
        is_bare_publish = _base_name(call.func) == "publish"
        for arg in candidates:
            ctor = self._ctor_class(arg, aliases)
            if ctor is not None:
                published[ctor].append(site)
                return
            # Registry-variable construction: ``cls = REG.get(...)`` then a
            # published ``cls(...)`` — resolves to every class in the registry.
            if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name):
                registry_classes = var_events.get(arg.func.id, set())
                if registry_classes:
                    for cls in registry_classes:
                        published[cls].append(site)
                    return
            if isinstance(arg, ast.Name):
                classes = set(var_events.get(arg.id, set()))
                direct = self._resolve(arg.id, aliases)
                if direct is not None:
                    classes.add(direct)
                if classes:
                    for cls in classes:
                        published[cls].append(site)
                    return
        if not is_test and not is_bare_publish:
            self.usage.unresolved_publishes.append(site)

    def _record_subscribe(
        self,
        node: ast.Call,
        var_lists: dict[str, set[str]],
        aliases: dict[str, str],
        site: Site,
    ) -> None:
        arg = _call_arg(node, position=0, keyword="event_type")
        if isinstance(arg, ast.Name):
            resolved = self._resolve(arg.id, aliases)
            if resolved is not None:
                self.usage.subscribed[resolved].append(site)
                return
            if arg.id in var_lists:
                for cls in var_lists[arg.id]:
                    self.usage.subscribed[cls].append(site)
                return
        self.usage.unresolved_subscribes.append(site)


# ============================================================================
# Event findings assembly
# ============================================================================


def _event_class_definition_site(codebase: ParsedCodebase, name: str) -> str | None:
    """Relative path of ``class <name>`` inside the events package, or None.

    Universe membership proves event ELIGIBILITY (a transitive BaseEvent
    subclass whose module is imported), not that the class exists. Absence from
    the universe therefore cannot be read as "deleted" — an accidental
    base-class edit, or a module missing from ``core/events/__init__.py``, drops
    a live class out of it. Only this scan proves the subject is gone, and only
    that may gate (Codex P2, PR #1188).

    Scoped to EVENTS_PACKAGE with the SAME predicate ``EventUniverse.build``
    uses, so the two can never disagree about where an event may live. A
    repo-wide scan would be worse than none here: an unrelated class that
    happens to share the name would mask a genuinely deleted event and silently
    drop it out of the gate (Codex round 5).
    """
    for path, tree in codebase.production.items():
        if EVENTS_PACKAGE not in path.parents:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == name:
                return codebase.rel(path)
    return None


def analyze_events(
    universe: EventUniverse, usage: EventUsage
) -> tuple[list[Finding], list[Finding]]:
    """Build (findings, exempted) for the event universe.

    Liveness rule: an event is publish-live iff it OR any descendant has a
    resolved publish site (an intermediate base is not dead while its children
    fly). Tier order: live -> UNVERIFIED (constructed in production, flow not
    traceable) -> WARNING (structurally dead).
    """
    findings: list[Finding] = []
    exempted: list[Finding] = []

    for cls, site in sorted(universe.classes.items()):
        family = {cls} | universe.descendants[cls]
        publish_live = any(usage.published.get(member) for member in family)
        subscribed = usage.subscribed.get(cls, [])

        if publish_live:
            if cls in PLANNED_EVENTS:
                findings.append(
                    Finding(
                        kind="planned-marking-masked",
                        severity=BloatSeverity.INFO,
                        subject=cls,
                        file=site.file,
                        line=site.line,
                        detail=(
                            "still staged, liveness unverifiable — a publish site "
                            "resolves to this class, but resolution over-approximates "
                            "(file-scoped variable index, class registries, inferred "
                            "publish wrappers), so the publication cannot be "
                            "attributed; KEEP the entry and verify wiring by hand"
                        ),
                        annotations=_blocker_note(PLANNED_EVENTS[cls]),
                        readiness=PLANNED_EVENTS[cls].readiness,
                    )
                )
            if not subscribed and not universe.descendants[cls]:
                findings.append(
                    Finding(
                        kind="event-never-subscribed",
                        severity=BloatSeverity.INFO,
                        subject=cls,
                        file=site.file,
                        line=site.line,
                        detail="published but no subscriber — fine if fire-and-forget",
                    )
                )
            continue

        constructed = [s for member in family for s in usage.constructed.get(member, [])]
        annotations = []
        if subscribed:
            annotations.append(
                f"has subscribers ({', '.join(str(s) for s in subscribed[:3])}) — dead wiring chain"
            )
        test_sites = [
            s
            for member in family
            for s in usage.test_published.get(member, []) + usage.test_constructed.get(member, [])
        ]
        if test_sites:
            annotations.append(f"referenced in tests ({len(test_sites)} sites)")

        if cls in PLANNED_EVENTS:
            # Subscriber wiring is intentional staging here, not a dead chain.
            planned_notes = []
            if subscribed:
                planned_notes.append(
                    f"subscribers staged at {', '.join(str(s) for s in subscribed[:3])}"
                )
            planned_notes.extend(a for a in annotations if "dead wiring chain" not in a)
            finding = Finding(
                kind="event-awaiting-wiring",
                severity=BloatSeverity.PLANNED,
                subject=cls,
                file=site.file,
                line=site.line,
                detail=f"unwired by intent — {PLANNED_EVENTS[cls].reason}",
                annotations=planned_notes + _blocker_note(PLANNED_EVENTS[cls]),
                readiness=PLANNED_EVENTS[cls].readiness,
            )
        elif constructed:
            finding = Finding(
                kind="event-publication-untraced",
                severity=BloatSeverity.UNVERIFIED,
                subject=cls,
                file=site.file,
                line=site.line,
                detail=(
                    f"constructed at {constructed[0]} but publication not "
                    "structurally traceable — verify manually"
                ),
                annotations=annotations,
            )
        else:
            finding = Finding(
                kind="event-never-published",
                severity=BloatSeverity.WARNING,
                subject=cls,
                file=site.file,
                line=site.line,
                detail="defined but never published nor constructed in production code",
                annotations=annotations,
            )

        if cls in EXEMPTED_EVENTS:
            finding.annotations.append(f"exempted: {EXEMPTED_EVENTS[cls]}")
            exempted.append(finding)
        elif cls in PLANNED_EVENTS:
            findings.extend(_with_ready_aging(PLANNED_EVENTS[cls], finding))
        else:
            findings.append(finding)

    # A PLANNED_EVENTS key absent from the universe is only STALE if the class
    # is really gone. Absence can also mean the class exists but stopped
    # resolving as a BaseEvent subclass — an inheritance defect, where deleting
    # the registry entry is the wrong repair — so the definition is checked
    # before anything gates.
    for cls in sorted(PLANNED_EVENTS):
        if cls in universe:
            continue
        defined_at = _event_class_definition_site(universe.codebase, cls)
        if defined_at is None:
            findings.append(
                Finding(
                    kind="planned-marking-stale",
                    severity=BloatSeverity.WARNING,
                    subject=cls,
                    file="core/events/",
                    line=0,
                    detail=(
                        "marked planned but no such event class exists — deleted, "
                        "renamed, or mistyped; remove from PLANNED_EVENTS"
                    ),
                    annotations=_blocker_note(PLANNED_EVENTS[cls]),
                    readiness=PLANNED_EVENTS[cls].readiness,
                )
            )
        else:
            findings.append(
                Finding(
                    kind="planned-marking-masked",
                    severity=BloatSeverity.INFO,
                    subject=cls,
                    file=defined_at,
                    line=0,
                    detail=(
                        "registered class exists but is outside the event universe "
                        "— it no longer resolves as a transitive BaseEvent subclass, "
                        "or its module is not imported in core/events/__init__.py. "
                        "Fix that, not the registry; KEEP the entry"
                    ),
                    annotations=_blocker_note(PLANNED_EVENTS[cls]),
                    readiness=PLANNED_EVENTS[cls].readiness,
                )
            )

    return findings, exempted


# ============================================================================
# Method analysis — Vulture liveness engine + SKUEL dispatch-knowledge filter
# ============================================================================


# Names constructed by query_route_factory.py at route registration
# (get_user_{d} / find_{d} / get_{d}_for_goal / get_{d}_for_habit).
QUERY_ROUTE_TEMPLATES = (
    "get_user_{d}",
    "find_{d}",
    "get_{d}_for_goal",
    "get_{d}_for_habit",
)


class DispatchKnowledge:
    """SKUEL's dynamic-dispatch vocabulary, collected structurally.

    Vulture cannot see ``getattr(service, name)`` when ``name`` is computed.
    Every collector here reads only literal configuration (kwargs, dict keys)
    and expands the runtime templates those literals feed. Expansion
    over-approximates in the safe direction: it may suppress a dead-method
    accusation, never create one. Anything string-shaped but unexplained is
    DEMOTED to needs-verification, not suppressed; getattr with a computed
    name is counted, not hidden (no silent caps).
    """

    METHOD_KWARG = "method_name"
    METHOD_KWARG_SUFFIX = "_method"

    # Constructors whose POSITIONAL argument at the given index is a service
    # method name. AIRouteSpec.method_name is field index 4 and the route
    # table in ai_routes.py passes it positionally, so the kwarg collector
    # alone misses every AI route's dispatch target.
    POSITIONAL_METHOD_ARGS: ClassVar[dict[str, int]] = {"AIRouteSpec": 4}

    # Constructors whose FIRST positional argument is an Activity Domain's
    # ``EntityType.<MEMBER>``: the domain they register is that member's
    # ``plural_slug()``, the same word a ``domain_name=`` literal would spell.
    ENTITY_TYPE_DOMAIN_CALLS: ClassVar[set[str]] = {"create_activity_domain_route_config"}

    # Operation-label constructs: their string argument names an operation for
    # error messages / Prometheus metrics and can never make a method
    # reachable, so it is NOT dispatch evidence and must not demote a vulture
    # finding. Known SKUEL constructs only (core/utils/decorators.py,
    # core/utils/metrics.py, the Errors factory's ``operation=`` kwarg) — any
    # other identifier-shaped string still demotes.
    LABEL_CALL_FIRST_ARG: ClassVar[set[str]] = {"with_error_handling", "track_query_metrics"}
    LABEL_KWARGS: ClassVar[set[str]] = {"operation"}

    def __init__(self, codebase: ParsedCodebase) -> None:
        self.codebase = codebase
        self.live: dict[str, str] = {}  # method name -> reason
        self.string_literals: dict[str, Site] = {}  # identifier-shaped constants
        self.unanalyzable_getattr: list[Site] = []
        self._domains: dict[str, Site] = {}
        self._entity_labels: set[str] = set()
        self._relationship_suffixes: set[str] = set()

    def collect(self) -> None:
        for path, tree in self.codebase.production.items():
            rel = self.codebase.rel(path)
            self._collect_calls(rel, tree)
            self._collect_identifier_strings(rel, tree)
        self._expand_templates()

    # -- call-site configuration ----------------------------------------------

    def _collect_calls(self, rel: str, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            site = Site(rel, node.lineno)
            callee = _base_name(node.func)

            if callee == "getattr":
                name_arg = node.args[1] if len(node.args) > 1 else None
                is_literal = isinstance(name_arg, ast.Constant) and isinstance(name_arg.value, str)
                if not is_literal:
                    self.unanalyzable_getattr.append(site)
                continue

            if callee in self.ENTITY_TYPE_DOMAIN_CALLS and node.args:
                domain = _activity_plural_slug(node.args[0])
                if domain is not None:
                    self._domains.setdefault(domain, site)

            positional_index = self.POSITIONAL_METHOD_ARGS.get(callee or "")
            if positional_index is not None and len(node.args) > positional_index:
                arg = node.args[positional_index]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    self.live.setdefault(arg.value, f"positional method arg ({callee}) at {site}")

            for kw in node.keywords:
                if kw.arg is None:
                    continue
                value = kw.value
                literal = (
                    value.value
                    if isinstance(value, ast.Constant) and isinstance(value.value, str)
                    else None
                )
                if literal is not None and (
                    kw.arg == self.METHOD_KWARG or kw.arg.endswith(self.METHOD_KWARG_SUFFIX)
                ):
                    self.live.setdefault(literal, f"literal method kwarg at {site}")
                elif literal is not None and kw.arg == "domain_name":
                    self._domains.setdefault(literal, site)
                elif literal is not None and kw.arg == "entity_label":
                    self._entity_labels.add(literal)
                elif kw.arg in ("outgoing_relationships", "incoming_relationships") and isinstance(
                    value, ast.Dict
                ):
                    # Dict KEYS are relationship method suffixes
                    # (relationship_registry.py -> get_{label}_{suffix}).
                    for key in value.keys:
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            self._relationship_suffixes.add(key.value)

    def _expand_templates(self) -> None:
        # Query-route templates per registered domain. Hyphenated domain names
        # also expand underscored (route slugs vs method identifiers).
        for domain, site in self._domains.items():
            variants = {domain, domain.replace("-", "_")}
            for template in QUERY_ROUTE_TEMPLATES:
                for variant in variants:
                    self.live.setdefault(
                        template.format(d=variant),
                        f"query route template for domain '{domain}' ({site})",
                    )
        # Relationship registry: get_{entity_label}_{suffix}, full cross
        # product of literal labels x literal suffixes (safe direction).
        for label in self._entity_labels:
            for suffix in self._relationship_suffixes:
                self.live.setdefault(
                    f"get_{label.lower()}_{suffix}",
                    f"relationship registry expansion ({label} x {suffix})",
                )

    # -- string-literal demotion tier ------------------------------------------

    def _collect_identifier_strings(self, rel: str, tree: ast.Module) -> None:
        """Identifier-shaped string constants in USED positions.

        A vulture finding matching one of these is demoted to
        needs-verification (likely dynamic dispatch), never suppressed.
        Bare-string statements (docstrings, prose) are inert, and so are
        operation-label strings (LABEL_CALL_FIRST_ARG / LABEL_KWARGS) — a
        method's own ``@with_error_handling("name")`` label must not shield
        it from a dead-method finding.
        """
        inert: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                callee = _base_name(node.func)
                if callee in self.LABEL_CALL_FIRST_ARG and node.args:
                    inert.add(id(node.args[0]))
                for kw in node.keywords:
                    if kw.arg in self.LABEL_KWARGS:
                        inert.add(id(kw.value))
            body = getattr(node, "body", None)
            if not isinstance(body, list):
                continue
            for stmt in body:
                if (
                    isinstance(stmt, ast.Expr)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    inert.add(id(stmt.value))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value.isidentifier()
                and id(node) not in inert
            ):
                self.string_literals.setdefault(node.value, Site(rel, node.lineno))


@dataclass
class MethodAnalysis:
    """Outcome of the vulture + dispatch-knowledge pipeline."""

    findings: list[Finding]
    exempted: list[Finding]
    suppressed: dict[str, str]  # method name -> dispatch reason
    total_candidates: int
    dispatch: DispatchKnowledge
    vulture_used_names: frozenset[str]


def _test_reference_index(codebase: ParsedCodebase) -> dict[str, int]:
    """name -> reference count across tests/ (attribute reads + imports)."""
    counts: dict[str, int] = defaultdict(int)
    for tree in codebase.tests.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                counts[node.attr] += 1
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    counts[alias.name] += 1
    return counts


def _definition_site_counts(codebase: ParsedCodebase) -> dict[str, int]:
    """name -> number of ``def``/``async def`` sites across production files.

    Vulture's liveness is NAME-based: a single ``self.backend.add_attendee(...)``
    marks every ``add_attendee`` in the tree used. So for a name defined at more
    than one site, "stopped being a candidate" no longer means "wired" — the
    engine simply cannot attribute the call to an owner. Counting definitions is
    what separates a PLANNED marking that rotted from one nothing can verify.
    """
    counts: dict[str, int] = defaultdict(int)
    for tree in codebase.production.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                counts[node.name] += 1
    return counts


def _definition_line(codebase: ParsedCodebase, rel: str, name: str) -> int:
    """Line where ``name`` is defined in ``rel``, or 0 when it is absent."""
    module = codebase.production.get(codebase.root / rel)
    if module is None:
        return 0
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return node.lineno
    return 0


class VultureScan(NamedTuple):
    """Vulture's unused-code candidates plus the used-name set that gates them.

    `used_names` is carried because it IS the suppressor: vulture marks a method used
    when ANY same-named attribute is loaded anywhere, so a name in this set cannot be
    reported dead regardless of which class defines it. Returning it lets the report
    quantify its own blind spot from the mechanism instead of a proxy (PR #876).
    """

    items: list
    used_names: frozenset[str]


def run_vulture(root: Path) -> VultureScan:
    """Vulture over the full first-party tree (whitelist included).

    min_confidence=60 is mechanics, not tuning: vulture assigns exactly 60 to
    unused functions/methods/properties, so 60 is the floor required to see
    them at all. The standalone --min-confidence 90 CLI run is unaffected.
    """
    import vulture

    v = vulture.Vulture()
    paths = [str(root / name) for name in FIRST_PARTY_ROOTS]
    paths.append(str(root / "vulture_whitelist.py"))
    v.scavenge(paths)
    return VultureScan(
        items=[
            item
            for item in v.get_unused_code(min_confidence=60)
            if item.typ in ("function", "method", "property")
        ],
        used_names=frozenset(v.used_names),
    )


def analyze_methods(codebase: ParsedCodebase, scan: VultureScan) -> MethodAnalysis:
    """Filter vulture's service-layer candidates through dispatch knowledge.

    Pipeline: scope to core/services -> drop names in the dispatch-live
    vocabulary (printed with reasons) -> demote names that appear as string
    literals (likely dynamic dispatch) -> annotate test references -> apply
    EXEMPTED_METHODS -> report the remainder.
    """
    dispatch = DispatchKnowledge(codebase)
    dispatch.collect()
    test_refs = _test_reference_index(codebase)

    findings: list[Finding] = []
    exempted: list[Finding] = []
    suppressed: dict[str, str] = {}
    total = 0

    for item in scan.items:
        rel = str(Path(item.filename).relative_to(codebase.root))
        if not rel.startswith(METHOD_SCOPE):
            continue
        total += 1
        name = item.name

        if name in dispatch.live:
            suppressed[name] = dispatch.live[name]
            continue

        annotations: list[str] = []
        if test_refs.get(name):
            annotations.append(f"referenced in tests ({test_refs[name]} sites)")

        planned_key = f"{rel}::{name}"
        if planned_key in PLANNED_METHODS:
            entry = PLANNED_METHODS[planned_key]
            findings.extend(
                _with_ready_aging(
                    entry,
                    Finding(
                        kind="method-awaiting-wiring",
                        severity=BloatSeverity.PLANNED,
                        subject=name,
                        file=rel,
                        line=item.first_lineno,
                        detail=f"unwired by intent — {entry.reason}",
                        annotations=annotations + _blocker_note(entry),
                        readiness=entry.readiness,
                    ),
                )
            )
            continue

        if name in dispatch.string_literals:
            finding = Finding(
                kind="method-needs-verification",
                severity=BloatSeverity.UNVERIFIED,
                subject=name,
                file=rel,
                line=item.first_lineno,
                detail=(
                    "unused per vulture, but the name appears as a string "
                    f"literal at {dispatch.string_literals[name]} — likely "
                    "dynamic dispatch, verify manually"
                ),
                annotations=annotations,
            )
        else:
            finding = Finding(
                kind="method-unused",
                severity=BloatSeverity.WARNING,
                subject=name,
                file=rel,
                line=item.first_lineno,
                detail=f"unused {item.typ} (vulture confidence {item.confidence})",
                annotations=annotations,
            )

        key = f"{rel}::{name}"
        if key in EXEMPTED_METHODS:
            finding.annotations.append(f"exempted: {EXEMPTED_METHODS[key]}")
            exempted.append(finding)
        else:
            findings.append(finding)

    # A planned method that stopped being a vulture candidate is one of two
    # things, and only ONE of them is provable here:
    #   definition gone -> stale. Certain: nothing exists at that path.
    #   definition still there -> MASKED, never stale. Vulture's liveness is
    #     NAME-based (see VultureScan.used_names): a single same-named `def`
    #     elsewhere, or one `x.name` attribute load anywhere in the tree, drops
    #     the candidate without any call reaching THIS definition. So "stopped
    #     being a candidate" cannot be read as "wired", and the marking may be
    #     perfectly true. Calling it stale would fail --check on honest staged
    #     work, clearable only by deleting the entry — which hides exactly the
    #     entries most likely to be forgotten. It also breaks this module's
    #     safe-direction rule: over-approximation may suppress a dead-code
    #     accusation, never create one.
    # Only METHOD_SCOPE keys ride this check — out-of-scope entries are never
    # vulture candidates here, so they get the existence-checked path below.
    flagged_keys = {f"{f.file}::{f.subject}" for f in findings + exempted}
    def_counts = _definition_site_counts(codebase)
    for planned_key in PLANNED_METHODS:
        rel, _, name = planned_key.rpartition("::")
        if not rel.startswith(METHOD_SCOPE) or planned_key in flagged_keys:
            continue
        def_line = _definition_line(codebase, rel, name)
        if def_line == 0:
            findings.append(
                Finding(
                    kind="planned-marking-stale",
                    severity=BloatSeverity.WARNING,
                    subject=name,
                    file=rel,
                    line=0,
                    detail=(
                        "marked planned but the method no longer exists at this "
                        "path — deleted or renamed; remove from PLANNED_METHODS"
                    ),
                    annotations=_blocker_note(PLANNED_METHODS[planned_key]),
                    readiness=PLANNED_METHODS[planned_key].readiness,
                )
            )
            continue

        sites = def_counts.get(name, 0)
        if sites > 1:
            why = f"'{name}' is defined at {sites} sites"
        elif name in scan.used_names:
            why = f"'{name}' is loaded as an attribute elsewhere in the tree"
        elif name in dispatch.live:
            why = f"dispatch knowledge lists '{name}' live — {dispatch.live[name]}"
        else:
            why = f"vulture no longer lists '{name}' as a candidate"
        findings.append(
            Finding(
                kind="planned-marking-masked",
                severity=BloatSeverity.INFO,
                subject=name,
                file=rel,
                line=def_line,
                detail=(
                    f"still staged, liveness unverifiable — {why}, and vulture "
                    "matches by NAME, so no call can be attributed to this "
                    "definition; KEEP the entry and verify wiring by hand"
                ),
                annotations=_blocker_note(PLANNED_METHODS[planned_key]),
                readiness=PLANNED_METHODS[planned_key].readiness,
            )
        )

    findings.extend(_out_of_scope_planned_findings(codebase))

    findings.sort(key=lambda f: (f.file, f.line))
    return MethodAnalysis(findings, exempted, suppressed, total, dispatch, scan.used_names)


def _out_of_scope_planned_findings(codebase: ParsedCodebase) -> list[Finding]:
    """Report PLANNED entries living outside METHOD_SCOPE (e.g. adapters/ query
    builders).

    The vulture pipeline never scopes to these files, so such entries can't
    ride the normal candidate→PLANNED demotion or its stale check. They are
    emitted directly as backlog items; the one verification possible without
    call analysis is existence — a deleted or renamed function turns the
    entry into a stale marking.
    """
    results: list[Finding] = []
    for planned_key, note in PLANNED_METHODS.items():
        rel, _, name = planned_key.rpartition("::")
        if rel.startswith(METHOD_SCOPE):
            continue
        def_line = _definition_line(codebase, rel, name)
        if def_line == 0:
            results.append(
                Finding(
                    kind="planned-marking-stale",
                    severity=BloatSeverity.WARNING,
                    subject=name,
                    file=rel,
                    line=0,
                    detail=(
                        "marked planned but the function no longer exists at this "
                        "path — deleted or renamed; remove from PLANNED_METHODS"
                    ),
                    annotations=_blocker_note(note),
                    readiness=note.readiness,
                )
            )
        else:
            results.extend(
                _with_ready_aging(
                    note,
                    Finding(
                        kind="method-awaiting-wiring",
                        severity=BloatSeverity.PLANNED,
                        subject=name,
                        file=rel,
                        line=def_line,
                        detail=f"unwired by intent — {note.reason}",
                        annotations=[
                            "outside METHOD_SCOPE — liveness not vulture-verified",
                            *_blocker_note(note),
                        ],
                        readiness=note.readiness,
                    ),
                )
            )
    return results


# ============================================================================
# Prompt templates — PLANNED backlog (ADR-082 D4)
# ============================================================================


def _collect_rendered_template_ids(codebase: ParsedCodebase) -> set[str]:
    """String-constant first args to any ``.render(...)`` / ``.get(...)`` call.

    Receiver-blind by design: any string handed to a render/get attribute call
    in production counts as a template reference. That OVER-collects, and the
    over-approximation runs the UNSAFE way for staleness — an unrelated
    ``settings.get("some_template_id")`` fabricates a became-live report — which
    is why a render-site match is reported as unverifiable, never as stale
    (Codex P2, PR #1188). Render sites that pass a variable template id are
    invisible here, so a PLANNED entry wired that way stays listed until removed
    by hand.
    """
    ids: set[str] = set()
    for tree in codebase.production.values():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("render", "get")
            ):
                arg = _call_arg(node, 0, "template_id")
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    ids.add(arg.value)
    return ids


def analyze_planned_templates(codebase: ParsedCodebase) -> list[Finding]:
    """PLANNED_TEMPLATES backlog: prompt templates staged with no render site.

    Templates are .md files, invisible to the event/method scanners, so
    entries are emitted directly (the _out_of_scope_planned_findings pattern).
    Only ONE verification is provable: existence (file deleted or renamed →
    stale). A constant-string ``.render()``/``.get()`` reference is collected
    receiver-blind, so it cannot be attributed to the prompt renderer — that
    case is reported as ``planned-marking-masked`` (INFO), the same
    safe-direction rule the method tier follows.
    """
    rendered = _collect_rendered_template_ids(codebase)
    results: list[Finding] = []
    for template_id, note in sorted(PLANNED_TEMPLATES.items()):
        rel = f"{TEMPLATES_DIR_REL}/{template_id}.md"
        if not (codebase.root / rel).is_file():
            results.append(
                Finding(
                    kind="planned-marking-stale",
                    severity=BloatSeverity.WARNING,
                    subject=template_id,
                    file=rel,
                    line=0,
                    detail=(
                        "marked planned but the template file no longer exists — "
                        "deleted or renamed; remove from PLANNED_TEMPLATES"
                    ),
                    annotations=_blocker_note(note),
                    readiness=note.readiness,
                )
            )
        elif template_id in rendered:
            results.append(
                Finding(
                    kind="planned-marking-masked",
                    severity=BloatSeverity.INFO,
                    subject=template_id,
                    file=rel,
                    line=0,
                    detail=(
                        "still staged, liveness unverifiable — a production "
                        f"`.render()`/`.get()` call passes '{template_id}', but the "
                        "collector is receiver-blind, so the call cannot be "
                        "attributed to the prompt renderer; KEEP the entry and "
                        "verify wiring by hand"
                    ),
                    annotations=_blocker_note(note),
                    readiness=note.readiness,
                )
            )
        else:
            results.extend(
                _with_ready_aging(
                    note,
                    Finding(
                        kind="template-awaiting-wiring",
                        severity=BloatSeverity.PLANNED,
                        subject=template_id,
                        file=rel,
                        line=1,
                        detail=f"unwired by intent — {note.reason}",
                        annotations=_blocker_note(note),
                        readiness=note.readiness,
                    ),
                )
            )
    return results


# ============================================================================
# Embedding field maps — PLANNED backlog over a DERIVED hollow set
# ============================================================================


class EntityTypeKey(NamedTuple):
    """One ``EntityType.X`` key of a dict literal: where it sits, and its value node."""

    line: int
    value: ast.expr


def read_entity_type_keys(
    codebase: ParsedCodebase, rel: str, name: str
) -> dict[str, EntityTypeKey]:
    """The ``EntityType.<MEMBER>`` keys of a module-level dict literal, by member name.

    AST, never import: the events package is not loaded at lint time, and the
    module's AST-only rule holds. The dict is a CONTRACT — every key is an
    ``EntityType.<MEMBER>`` attribute access — so any other shape (module or
    name missing from the parsed tree, a non-literal value, a computed key, a
    ``**`` spread) ABORTS the run. A set the reader cannot see whole is one it
    can neither accuse nor exonerate, and "zero hollow maps" over an unread
    dict would be the lie the tier exists to prevent (the
    ``load_deferred_work_headings`` rule: fail-fast applied to the tool).
    """
    tree = codebase.production.get(codebase.root / rel)
    if tree is None:
        raise FileNotFoundError(
            f"{rel} is not in the parsed production tree — {name} cannot be read"
        )
    for node in tree.body:
        target: str | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            target, value = node.targets[0].id, node.value
        if target != name:
            continue
        if not isinstance(value, ast.Dict):
            raise ValueError(f"{rel}::{name} is not a dict literal — its keys cannot be read")
        keys: dict[str, EntityTypeKey] = {}
        for key, item in zip(value.keys, value.values, strict=True):
            if (
                isinstance(key, ast.Attribute)
                and isinstance(key.value, ast.Name)
                and key.value.id == "EntityType"
            ):
                keys[key.attr] = EntityTypeKey(key.lineno, item)
            else:
                where = f"line {item.lineno}" if key is None else f"line {key.lineno}"
                raise ValueError(
                    f"{rel}::{name} has a key that is not EntityType.<MEMBER> ({where}) — "
                    "the reader cannot see the set whole"
                )
        return keys
    raise ValueError(f"{rel} defines no module-level {name}")


def _entity_type_member(node: ast.expr | None) -> str | None:
    """``EntityType.X`` → ``"X"``; anything else → None."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "EntityType"
    ):
        return node.attr
    return None


def _bound_entity_type(cls: ast.ClassDef) -> str | None:
    """The member a class binds as its ``entity_type`` default, if any.

    Two shapes in the model tree: ``class Leaf(Base, entity_type=EntityType.X):``
    (every concrete leaf) and
    ``entity_type: EntityType = EntityType.X`` (the ``Entity`` base).
    """
    for keyword in cls.keywords:
        if keyword.arg == "entity_type":
            member = _entity_type_member(keyword.value)
            if member is not None:
                return member
    for stmt in cls.body:
        if (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "entity_type"
        ):
            return _entity_type_member(stmt.value)
    return None


class ModelFieldIndex:
    """EntityType member name → every annotated field name on the model that binds it.

    Built from the parsed production tree: a model is any class that binds
    ``entity_type=EntityType.X`` in its class header or body
    (``_bound_entity_type``); its fields are its own annotated names plus
    those of every class its bases name, resolved by terminal name across the
    whole tree (``_base_name``) — so ``EntryReport`` sees ``Entity``'s
    ``content`` and ``summary``. Where several classes bind one member
    (``Entity`` itself defaults to ``EntityType.KU`` beside ``Ku``) or share a
    base name, their fields are UNIONED, and ClassVar annotations count too:
    over-approximation in the safe direction — a wider field set can only
    SUPPRESS a phantom-field report, never create one.

    The one blind spot runs the OTHER way: ``_get_field_value`` reads with
    ``getattr``, but ``fields()`` records annotated names only, so any
    runtime-readable attribute that carries no annotation — a ``@property``,
    a ``cached_property``, a bare class attribute, any descriptor — named in
    a map reads as a phantom: a false advisory (INFO, never gates;
    ``test_live_embedding_map_tier_is_clean`` surfaces it for the author to
    resolve). Measured 2026-08-30 with ``hasattr`` over every map field on
    its bound model: none resolves as a non-dataclass attribute, so the blind
    spot is documented, not live (Codex P3, PR #1193).
    """

    def __init__(self, codebase: ParsedCodebase) -> None:
        self._classes: dict[str, list[ast.ClassDef]] = defaultdict(list)
        self._models: dict[str, list[ast.ClassDef]] = defaultdict(list)
        self._codebase = codebase

    def build(self) -> ModelFieldIndex:
        for tree in self._codebase.production.values():
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    self._classes[node.name].append(node)
                    member = _bound_entity_type(node)
                    if member is not None:
                        self._models[member].append(node)
        return self

    def fields(self, member: str) -> frozenset[str] | None:
        """None when no parsed class binds the member — unexaminable, not clean."""
        roots = self._models.get(member)
        if not roots:
            return None
        names: set[str] = set()
        seen: set[int] = set()
        stack = list(roots)
        while stack:
            cls = stack.pop()
            if id(cls) in seen:
                continue
            seen.add(id(cls))
            for stmt in cls.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    names.add(stmt.target.id)
            for base in cls.bases:
                base_name = _base_name(base)
                if base_name is not None:
                    stack.extend(self._classes.get(base_name, []))
        return frozenset(names)


def _string_tuple(node: ast.expr) -> tuple[str, ...] | None:
    """A literal tuple of string constants, or None for any other shape."""
    if not isinstance(node, ast.Tuple):
        return None
    names: list[str] = []
    for element in node.elts:
        if not (isinstance(element, ast.Constant) and isinstance(element.value, str)):
            return None
        names.append(element.value)
    return tuple(names)


@dataclass
class EmbeddingMapAnalysis:
    """The tier's findings plus what its ADVISORY half could not examine."""

    findings: list[Finding]
    # Map keys whose EntityType no parsed class binds, or whose value is not a
    # literal tuple of strings — the phantom-field check skipped them. Printed
    # in Limitations, never hidden (no silent caps).
    unexaminable: list[str]


def analyze_planned_embedding_maps(codebase: ParsedCodebase) -> EmbeddingMapAnalysis:
    """PLANNED_EMBEDDING_MAPS backlog over the DERIVED hollow set, plus one advisory.

    The hollow set is ``set(EMBEDDING_FIELD_MAPS) - set(EMBEDDING_EVENT_TYPES)``,
    both dict literals read by AST — a map with no event class has no
    producer, so nothing builds text for it. Four kinds:

    - registered key absent from the field map → ``planned-marking-stale``
      (WARNING): the subject is GONE, proven by the same read that derives the
      set.
    - hollow member with NO registration → ``embedding-map-unregistered``
      (WARNING, gates — ruled 2026-08-29): the one place a hollow map can be
      declared intentional is this registry, so an undeclared one is an
      accident or abandoned work, and provably so. It is about a map entry,
      not a registry entry, so it carries NO readiness and never appears in
      ``--ready``.
    - registered key now in the event map → ``planned-marking-masked`` (INFO,
      never stale): an event class is not a producer that passes the type —
      RESOURCE is in the event map and its only producer is vault ingestion.
    - ADVISORY, forever: ``embedding-map-phantom-field`` (INFO) — a mapped name
      that is no annotated field of the bound model, bases included (the
      CHOICE/``outcome`` class, which sat in the tree until a comment recorded
      it). Never more than advisory because ``_get_field_value`` also reads
      ingestion / Neo4j property dicts, so a dict-only key is legitimate; and
      it is blind to the inverse — a field that EXISTS (inherited) but no
      writer populates (EntryReport's ``content``) is a writer fact, found by
      review.
    """
    field_maps = read_entity_type_keys(codebase, EMBEDDING_MAPS_REL, EMBEDDING_MAPS_NAME)
    event_types = read_entity_type_keys(codebase, EMBEDDING_EVENTS_REL, EMBEDDING_EVENTS_NAME)
    hollow = set(field_maps) - set(event_types)
    results: list[Finding] = []
    for member, note in sorted(PLANNED_EMBEDDING_MAPS.items()):
        if member not in field_maps:
            results.append(
                Finding(
                    kind="planned-marking-stale",
                    severity=BloatSeverity.WARNING,
                    subject=member,
                    file=EMBEDDING_MAPS_REL,
                    line=0,
                    detail=(
                        f"marked planned but {EMBEDDING_MAPS_NAME} no longer has an "
                        f"EntityType.{member} entry — deleted or renamed; remove from "
                        "PLANNED_EMBEDDING_MAPS"
                    ),
                    annotations=_blocker_note(note),
                    readiness=note.readiness,
                )
            )
        elif member in event_types:
            results.append(
                Finding(
                    kind="planned-marking-masked",
                    severity=BloatSeverity.INFO,
                    subject=member,
                    file=EMBEDDING_MAPS_REL,
                    line=field_maps[member].line,
                    detail=(
                        f"still staged, liveness unverifiable — {EMBEDDING_EVENTS_NAME} now "
                        f"carries EntityType.{member}, but an event class is not a producer "
                        "that passes the type (RESOURCE's only producer is vault ingestion); "
                        "KEEP the entry and verify a publish site by hand"
                    ),
                    annotations=_blocker_note(note),
                    readiness=note.readiness,
                )
            )
        else:
            results.extend(
                _with_ready_aging(
                    note,
                    Finding(
                        kind="embedding-map-awaiting-wiring",
                        severity=BloatSeverity.PLANNED,
                        subject=member,
                        file=EMBEDDING_MAPS_REL,
                        line=field_maps[member].line,
                        detail=f"unwired by intent — {note.reason}",
                        annotations=_blocker_note(note),
                        readiness=note.readiness,
                    ),
                )
            )
    results.extend(
        Finding(
            kind="embedding-map-unregistered",
            severity=BloatSeverity.WARNING,
            subject=member,
            file=EMBEDDING_MAPS_REL,
            line=field_maps[member].line,
            detail=(
                f"hollow field map — EntityType.{member} has no event class in "
                f"{EMBEDDING_EVENTS_NAME} and no PLANNED_EMBEDDING_MAPS entry, so nothing "
                "builds text for it and nothing says that is intended; register it "
                "(staged) or delete the map (abandoned)"
            ),
        )
        for member in sorted(hollow - set(PLANNED_EMBEDDING_MAPS))
    )

    models = ModelFieldIndex(codebase).build()
    unexaminable: list[str] = []
    for member, key in sorted(field_maps.items()):
        fields = models.fields(member)
        mapped = _string_tuple(key.value)
        if fields is None or mapped is None:
            unexaminable.append(member)
            continue
        phantoms = [name for name in mapped if name not in fields]
        if phantoms:
            results.append(
                Finding(
                    kind="embedding-map-phantom-field",
                    severity=BloatSeverity.INFO,
                    subject=member,
                    file=EMBEDDING_MAPS_REL,
                    line=key.line,
                    detail=(
                        f"maps {phantoms} but no annotated field of that name exists on the "
                        f"model bound to EntityType.{member} (bases included) — on the model "
                        "path the name contributes nothing (the CHOICE/'outcome' class)"
                    ),
                    annotations=[
                        "ADVISORY — _get_field_value also reads ingestion / Neo4j property "
                        "dicts, so a dict-only key is legitimate; verify by hand and record "
                        "the verdict in the map's comment"
                    ],
                )
            )
    return EmbeddingMapAnalysis(results, unexaminable)


# ============================================================================
# PLANNED-tier aging — backlog size + oldest staging decision
# ============================================================================


@dataclass(frozen=True)
class ReadinessAging:
    """One readiness class of a PLANNED registry: entry count + oldest ``since``."""

    entries: int
    oldest: date | None

    def to_json(self) -> dict[str, object]:
        return {
            "entries": self.entries,
            "oldest": self.oldest.isoformat() if self.oldest else None,
        }


@dataclass(frozen=True)
class PlannedAging:
    """Aging summary for one PLANNED registry.

    Reads ``PlannedEntry.since`` — the structured staging-decision date every
    entry must carry — so there is nothing to extract and nothing to miss.
    ``oldest`` is None only for an empty registry. ``ready`` / ``delayed``
    split the same registry by Readiness: a DELAYED entry aging is expected,
    a READY one aging is the signal (see READY_AGING_DAYS).
    """

    tier: str
    entries: int
    oldest: date | None
    ready: ReadinessAging
    delayed: ReadinessAging

    def to_json(self) -> dict[str, object]:
        # weekly-janitor.yml jq-reads every key here — additive changes only.
        return {
            "tier": self.tier,
            "entries": self.entries,
            "oldest": self.oldest.isoformat() if self.oldest else None,
            "ready": self.ready.to_json(),
            "delayed": self.delayed.to_json(),
        }


def _readiness_aging(registry: dict[str, PlannedEntry], readiness: Readiness) -> ReadinessAging:
    dates = [entry.since for entry in registry.values() if entry.readiness is readiness]
    return ReadinessAging(entries=len(dates), oldest=min(dates) if dates else None)


def summarize_planned_aging(tier: str, registry: dict[str, PlannedEntry]) -> PlannedAging:
    """Count a PLANNED registry and find its oldest staging decision, per class.

    An entry ages from its ``since`` — the first ruling that staged it, never
    a later re-ruling — which is exactly what that field is defined to hold.
    """
    dates = [entry.since for entry in registry.values()]
    return PlannedAging(
        tier=tier,
        entries=len(registry),
        oldest=min(dates) if dates else None,
        ready=_readiness_aging(registry, Readiness.READY),
        delayed=_readiness_aging(registry, Readiness.DELAYED),
    )


def json_document(findings: list[Finding], aging: list[PlannedAging]) -> dict[str, object]:
    """The --json document. weekly-janitor.yml reads ``.findings`` and
    ``.planned_aging`` with jq — renaming either key breaks the scheduled
    report silently."""
    return {
        "findings": [f.to_json() for f in findings],
        "planned_aging": [a.to_json() for a in aging],
    }


# ============================================================================
# Reporting
# ============================================================================


def print_planned_aging(summaries: list[PlannedAging]) -> None:
    if not summaries:
        return
    print(
        f"\n{Colors.BOLD}◷ PLANNED-tier aging (backlog size + oldest staging "
        f"decision, per readiness){Colors.RESET}"
    )
    today = date.today()
    for summary in summaries:
        if summary.oldest is None:
            print(f"  {summary.tier}: 0 entries — empty")
            continue
        classes = []
        for readiness, aging in (
            (Readiness.READY, summary.ready),
            (Readiness.DELAYED, summary.delayed),
        ):
            note = f"{aging.entries} {readiness.value}"
            if aging.oldest is not None:
                note += (
                    f" (oldest {aging.oldest.isoformat()}, {(today - aging.oldest).days} days ago)"
                )
            classes.append(note)
        print(f"  {summary.tier}: {summary.entries} entries — {', '.join(classes)}")


def _print_finding(finding: Finding) -> None:
    mark = {
        BloatSeverity.WARNING: f"{Colors.RED}✗{Colors.RESET}",
        BloatSeverity.UNVERIFIED: f"{Colors.YELLOW}?{Colors.RESET}",
        BloatSeverity.INFO: f"{Colors.CYAN}i{Colors.RESET}",
        BloatSeverity.PLANNED: f"{Colors.BLUE}◷{Colors.RESET}",
    }[finding.severity]
    print(f"  {mark} {Colors.BOLD}{finding.subject}{Colors.RESET}  ({finding.file}:{finding.line})")
    print(f"      {finding.detail}")
    for note in finding.annotations:
        print(f"      {Colors.YELLOW}⚠ {note}{Colors.RESET}")


class _Partition(NamedTuple):
    """One tier's findings split for printing.

    The printers bucket by severity; the planned-marking kinds (stale, masked,
    ready-aging, blocker-missing) and the embedding-map tier's two own kinds
    (unregistered, phantom-field) are pulled out by NAME so each prints under
    its own heading instead of its severity's generic one — an INFO ready-aging
    finding under "published but never subscribed", or a WARNING blocker-missing
    under "structurally dead events", would be a lie about what it is.
    """

    by_severity: dict[BloatSeverity, list[Finding]]
    stale: list[Finding]
    masked: list[Finding]
    ready_aging: list[Finding]
    blocker_missing: list[Finding]
    unregistered: list[Finding]
    phantom_field: list[Finding]


def _partition(findings: list[Finding]) -> _Partition:
    by_severity: dict[BloatSeverity, list[Finding]] = defaultdict(list)
    stale: list[Finding] = []
    masked: list[Finding] = []
    ready_aging: list[Finding] = []
    blocker_missing: list[Finding] = []
    unregistered: list[Finding] = []
    phantom_field: list[Finding] = []
    for finding in findings:
        if finding.kind == "planned-marking-stale":
            stale.append(finding)
        elif finding.kind == "planned-marking-masked":
            masked.append(finding)
        elif finding.kind == "planned-ready-aging":
            ready_aging.append(finding)
        elif finding.kind == "planned-blocker-missing":
            blocker_missing.append(finding)
        elif finding.kind == "embedding-map-unregistered":
            unregistered.append(finding)
        elif finding.kind == "embedding-map-phantom-field":
            phantom_field.append(finding)
        else:
            by_severity[finding.severity].append(finding)
    return _Partition(
        by_severity, stale, masked, ready_aging, blocker_missing, unregistered, phantom_field
    )


BLOCKER_MISSING_TITLE = (
    "Planned entries whose blocked_by points at nothing — fix the pointer; these FAIL --check"
)


def _print_block(items: list[Finding], title: str, color: str | None = None) -> None:
    if not items:
        return
    # Resolved at CALL time: Colors.disable() (non-tty stdout) empties the class
    # attributes after import, so a default bound at definition would keep the
    # escape while RESET had already gone blank (Codex P2, PR #1190).
    color = Colors.YELLOW if color is None else color
    print(f"\n{color}{title} ({len(items)}):{Colors.RESET}\n")
    for finding in items:
        _print_finding(finding)


def _print_planned_blocks(planned: list[Finding], ready_aging: list[Finding]) -> None:
    """The PLANNED block of any tier: READY first — the actionable slice
    leads — then DELAYED, then the READY entries over READY_AGING_DAYS, each
    labelled. Definitions live on the Readiness docstring, not here."""
    for readiness, label in (
        (Readiness.READY, "READY — only the wiring is missing"),
        (Readiness.DELAYED, "DELAYED — waits on a decision or an absent surface"),
    ):
        _print_block([f for f in planned if f.readiness is readiness], f"Planned, {label}")
    _print_block(
        ready_aging,
        f"READY for more than {READY_AGING_DAYS} days — wire it or delete the entry",
    )


def print_event_report(
    universe: EventUniverse,
    usage: EventUsage,
    findings: list[Finding],
    exempted: list[Finding],
    verbose: bool,
) -> None:
    print(f"\n{Colors.BOLD}🔔 Events Analysis{Colors.RESET}")
    registry = universe.registry_size()
    registry_note = (
        f" (EVENT_REGISTRY hand-written, lists {registry})"
        if registry is not None
        else " (EVENT_REGISTRY derived — no literal to drift)"
    )
    print(
        f"  Event universe (transitive BaseEvent subclasses): {len(universe.classes)}{registry_note}"
    )
    resolved_pubs = sum(len(v) for v in usage.published.values())
    resolved_subs = sum(len(v) for v in usage.subscribed.values())
    print(
        f"  Resolved publish sites: {resolved_pubs}  (unresolved: {len(usage.unresolved_publishes)})"
    )
    print(
        f"  Resolved subscriptions: {resolved_subs}  (unresolved: {len(usage.unresolved_subscribes)})"
    )

    # Self-diagnostic: a scanner finding nothing is more likely broken than
    # the codebase being silent (fail-fast applied to the tool itself).
    if resolved_pubs == 0 or resolved_subs == 0:
        print(
            f"\n{Colors.RED}{Colors.BOLD}🚨 SELF-DIAGNOSTIC: zero resolved "
            f"{'publish sites' if resolved_pubs == 0 else 'subscriptions'} — "
            f"the collector is almost certainly broken. Do not trust this report.{Colors.RESET}"
        )

    parts = _partition(findings)
    _print_block(parts.by_severity.get(BloatSeverity.WARNING, []), "Structurally dead events")
    _print_block(
        parts.by_severity.get(BloatSeverity.UNVERIFIED, []),
        "Constructed but publication untraced — verify manually",
    )
    _print_planned_blocks(parts.by_severity.get(BloatSeverity.PLANNED, []), parts.ready_aging)
    _print_block(
        parts.by_severity.get(BloatSeverity.INFO, []),
        "Published but never subscribed (may be intentional)",
    )
    _print_block(
        parts.masked,
        "Planned, liveness unverifiable — publication not attributable, KEEP the entry",
    )
    _print_block(
        parts.stale,
        "Stale planned markings — remove from PLANNED_EVENTS; these FAIL --check",
        color=Colors.RED,
    )
    _print_block(parts.blocker_missing, BLOCKER_MISSING_TITLE, color=Colors.RED)

    if not findings:
        print(f"\n  {Colors.GREEN}✓ No event findings.{Colors.RESET}")

    if exempted:
        print(
            f"\n  {Colors.DIM}exempted ({len(exempted)}): "
            f"{', '.join(f.subject for f in exempted)}{Colors.RESET}"
        )

    if verbose and usage.unresolved_publishes:
        print(f"\n{Colors.DIM}Unresolved publish sites:{Colors.RESET}")
        for site in usage.unresolved_publishes:
            print(f"  {Colors.DIM}{site}{Colors.RESET}")
    if verbose and usage.unresolved_subscribes:
        print(f"\n{Colors.DIM}Unresolved subscription sites:{Colors.RESET}")
        for site in usage.unresolved_subscribes:
            print(f"  {Colors.DIM}{site}{Colors.RESET}")


def print_method_report(analysis: MethodAnalysis, verbose: bool) -> None:
    print(
        f"\n{Colors.BOLD}🔧 Service Methods Analysis (vulture + dispatch knowledge){Colors.RESET}"
    )
    print(f"  Vulture candidates in {METHOD_SCOPE}: {analysis.total_candidates}")
    print(
        f"  Suppressed by dispatch knowledge: {len(analysis.suppressed)}  "
        f"(dynamic-dispatch vocabulary: {len(analysis.dispatch.live)} names)"
    )

    parts = _partition(analysis.findings)
    dead = parts.by_severity.get(BloatSeverity.WARNING, [])
    demoted = parts.by_severity.get(BloatSeverity.UNVERIFIED, [])

    if dead:
        print(
            f"\n{Colors.YELLOW}Unused service methods "
            f"({len(dead)}) — verify before deleting:{Colors.RESET}\n"
        )
        by_file: dict[str, list[Finding]] = defaultdict(list)
        for finding in dead:
            by_file[finding.file].append(finding)
        for file in sorted(by_file):
            print(f"  {Colors.BOLD}{file}{Colors.RESET}")
            for finding in by_file[file]:
                print(f"    {Colors.RED}✗{Colors.RESET} {finding.subject}  (line {finding.line})")
                for note in finding.annotations:
                    print(f"        {Colors.YELLOW}⚠ {note}{Colors.RESET}")
            print()
    else:
        print(f"\n  {Colors.GREEN}✓ No unused service methods.{Colors.RESET}")

    if demoted:
        print(
            f"{Colors.YELLOW}Needs verification — name appears as a string "
            f"literal, likely dynamic dispatch ({len(demoted)}):{Colors.RESET}\n"
        )
        for finding in demoted:
            _print_finding(finding)

    _print_planned_blocks(parts.by_severity.get(BloatSeverity.PLANNED, []), parts.ready_aging)
    _print_block(parts.masked, "Planned, liveness unverifiable — name-masked, KEEP the entry")
    _print_block(
        parts.stale,
        "Stale planned markings — remove from PLANNED_METHODS; these FAIL --check",
        color=Colors.RED,
    )
    _print_block(parts.blocker_missing, BLOCKER_MISSING_TITLE, color=Colors.RED)

    if analysis.exempted:
        print(
            f"\n  {Colors.DIM}exempted ({len(analysis.exempted)}): "
            f"{', '.join(f.subject for f in analysis.exempted)}{Colors.RESET}"
        )

    if verbose and analysis.suppressed:
        print(f"\n{Colors.DIM}Suppressed by dispatch knowledge:{Colors.RESET}")
        for name, reason in sorted(analysis.suppressed.items()):
            print(f"  {Colors.DIM}{name}: {reason}{Colors.RESET}")
    if verbose and analysis.dispatch.unanalyzable_getattr:
        print(f"\n{Colors.DIM}Unanalyzable getattr sites:{Colors.RESET}")
        for site in analysis.dispatch.unanalyzable_getattr:
            print(f"  {Colors.DIM}{site}{Colors.RESET}")


def print_template_report(findings: list[Finding]) -> None:
    if not findings:
        return
    print(f"\n{Colors.BOLD}📄 Prompt Templates (PLANNED backlog){Colors.RESET}")
    parts = _partition(findings)
    _print_planned_blocks(parts.by_severity.get(BloatSeverity.PLANNED, []), parts.ready_aging)
    _print_block(
        parts.masked,
        "Planned, liveness unverifiable — receiver-blind render match, KEEP the entry",
    )
    _print_block(
        parts.stale,
        "Stale planned markings — remove from PLANNED_TEMPLATES; these FAIL --check",
        color=Colors.RED,
    )
    _print_block(parts.blocker_missing, BLOCKER_MISSING_TITLE, color=Colors.RED)


UNREGISTERED_TITLE = (
    "Hollow embedding field maps with no PLANNED_EMBEDDING_MAPS entry — register or "
    "delete; these FAIL --check"
)
PHANTOM_FIELD_TITLE = (
    "Embedding field maps naming no field of their model — advisory, verify by hand"
)


def print_embedding_map_report(analysis: EmbeddingMapAnalysis) -> None:
    if not analysis.findings:
        return
    print(f"\n{Colors.BOLD}🧭 Embedding field maps (PLANNED backlog){Colors.RESET}")
    parts = _partition(analysis.findings)
    _print_planned_blocks(parts.by_severity.get(BloatSeverity.PLANNED, []), parts.ready_aging)
    _print_block(
        parts.masked,
        "Planned, liveness unverifiable — an event class is not a producer, KEEP the entry",
    )
    _print_block(
        parts.stale,
        "Stale planned markings — remove from PLANNED_EMBEDDING_MAPS; these FAIL --check",
        color=Colors.RED,
    )
    _print_block(parts.unregistered, UNREGISTERED_TITLE, color=Colors.RED)
    _print_block(parts.phantom_field, PHANTOM_FIELD_TITLE, color=Colors.CYAN)
    _print_block(parts.blocker_missing, BLOCKER_MISSING_TITLE, color=Colors.RED)


def print_ready_report(examined: list[tuple[str, list[Finding]]]) -> None:
    """``--ready``: the READY slice of every examined tier and nothing else.

    A filter over the full analyses' findings, never a registry-only read: a
    READY entry the run found masked or stale prints in the state the run
    found it (its detail says which), so the short list tells the same truth
    the full report does, minus everything that is not READY.
    """
    print(f"\n{Colors.BOLD}◷ READY PLANNED entries — only the wiring is missing{Colors.RESET}")
    for tier, findings in examined:
        parts = _partition([f for f in findings if f.readiness is Readiness.READY])
        planned = parts.by_severity.get(BloatSeverity.PLANNED, [])
        count = len(planned) + len(parts.masked) + len(parts.stale)
        print(f"\n{Colors.BOLD}{tier}{Colors.RESET}: {count} READY")
        _print_planned_blocks(planned, parts.ready_aging)
        _print_block(
            parts.masked, "READY but liveness unverifiable — KEEP the entry, verify by hand"
        )
        _print_block(
            parts.stale,
            "READY but the subject is GONE — remove the entry; FAILS --check",
            color=Colors.RED,
        )
        _print_block(
            parts.blocker_missing,
            "READY but its blocked_by points at nothing — fix the pointer; FAILS --check",
            color=Colors.RED,
        )


def print_summary(findings: list[Finding], ran: list[str]) -> None:
    """The one-line verdict. ``ran`` names what this run examined — templates
    ride the full report only (mirrors the analyze_planned_templates gate)."""
    warnings = [f for f in findings if f.severity is BloatSeverity.WARNING]
    stale = [f for f in warnings if f.kind == "planned-marking-stale"]
    dangling = [f for f in warnings if f.kind == "planned-blocker-missing"]
    unregistered = [f for f in warnings if f.kind == "embedding-map-unregistered"]
    planned = [f for f in findings if f.severity is BloatSeverity.PLANNED]
    ready_aging = [f for f in findings if f.kind == "planned-ready-aging"]
    other = len(findings) - len(warnings) - len(planned) - len(ready_aging)
    aging_note = f", {len(ready_aging)} READY over {READY_AGING_DAYS} days" if ready_aging else ""
    print(f"\n{Colors.BOLD}{'=' * 78}{Colors.RESET}")
    if warnings:
        dead_count = len(warnings) - len(stale) - len(dangling) - len(unregistered)
        parts = []
        if dead_count:
            parts.append(f"{dead_count} structurally-dead findings")
        if stale:
            parts.append(f"{len(stale)} stale PLANNED markings")
        if dangling:
            parts.append(f"{len(dangling)} dangling blocked_by pointers")
        if unregistered:
            parts.append(f"{len(unregistered)} unregistered hollow embedding maps")
        print(
            f"{Colors.YELLOW}{' + '.join(parts)} "
            f"(+{other} unverified/info, {len(planned)} planned{aging_note}). "
            f"Verify before deleting.{Colors.RESET}"
        )
    else:
        print(
            f"{Colors.GREEN}✅ No structurally-dead findings within scope "
            f"({'/'.join(ran)})"
            f"{f' ({len(planned)} planned{aging_note})' if planned else ''}.{Colors.RESET}"
        )


def gate_fails(findings: list[Finding]) -> bool:
    """The ``--check`` predicate: severity-based, WARNING only. Every
    advisory kind (INFO, UNVERIFIED, PLANNED) passes by construction."""
    return any(f.severity is BloatSeverity.WARNING for f in findings)


def print_limitations(
    codebase: ParsedCodebase,
    usage: EventUsage | None,
    methods: MethodAnalysis | None,
    embedding: EmbeddingMapAnalysis | None,
) -> None:
    print(f"\n{Colors.BOLD}📏 Limitations (read before acting on findings){Colors.RESET}")
    print(
        "  - Scope: event lifecycle, service-method liveness, prompt-template "
        "wiring, and embedding field maps ONLY. Dataclasses, fields, enum members, "
        "and config knobs are never examined — a clean run is NOT evidence those are live."
    )
    if embedding is not None:
        print(
            "  - Embedding field maps: a phantom-field report is ADVISORY — "
            "_get_field_value also reads ingestion / Neo4j property dicts, so a "
            "dict-only key is legitimate, and a field that exists but no writer "
            "populates is invisible to a name check."
            + (
                f" {len(embedding.unexaminable)} map entries could not be examined "
                f"(no parsed model binds the type, or the value is not a literal tuple): "
                f"{', '.join(embedding.unexaminable)}."
                if embedding.unexaminable
                else ""
            )
        )
    if usage is not None:
        print(
            f"  - {len(usage.unresolved_publishes)} publish and "
            f"{len(usage.unresolved_subscribes)} subscribe sites could not be "
            "resolved to an event class (run --verbose for locations)."
        )
        print(
            "  - No cross-file dataflow by design: events that travel between "
            "files before publication land in the UNVERIFIED tier, not WARNING."
        )
    if methods is not None:
        print(
            f"  - {len(methods.dispatch.unanalyzable_getattr)} getattr sites use a "
            "computed name — methods reachable only through them may be falsely "
            "flagged (run --verbose for locations)."
        )
        invisible, total = measure_vulture_blind_spot(codebase, methods.vulture_used_names)
        print(
            "  - Vulture name-collision: a method is treated as used when ANY same-named "
            "attribute is loaded anywhere, so it cannot be reported dead regardless of "
            f"which class defines it. Measured across {METHOD_SCOPE} (this report's own "
            f"scope): {invisible} of {total} methods ({invisible * 100 // total}%) have a "
            "name in vulture's used set — a clean run is NOT evidence those are live."
        )
    if codebase.syntax_errors:
        print(
            f"  - {Colors.RED}{len(codebase.syntax_errors)} files failed to parse "
            f"— their usage is INVISIBLE to this report:{Colors.RESET}"
        )
        for err in codebase.syntax_errors:
            print(f"      {err}")


# ============================================================================
# CLI
# ============================================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Detect unused code in SKUEL (AST-sound)")
    parser.add_argument("--events-only", action="store_true", help="Check events only")
    parser.add_argument("--methods-only", action="store_true", help="Check methods only")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if WARNING findings survive (advisory otherwise)",
    )
    # Two output shapes, one at a time: --json is the full document (filter on
    # .readiness with jq); --ready is the READY slice of the text report.
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", dest="as_json", help="Emit findings as JSON")
    output.add_argument(
        "--ready",
        action="store_true",
        dest="ready_only",
        help=(
            "Print only READY PLANNED entries across the examined tiers "
            "(the analyses still run in full; --check is unaffected)"
        ),
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()

    if not sys.stdout.isatty():
        Colors.disable()

    check_events = not args.methods_only
    check_methods = not args.events_only
    # The per-analysis reports print only in the default text mode.
    full_report = not args.as_json and not args.ready_only

    # --json and --ready both reserve stdout for the requested shape — the
    # document, or the READY slice — so progress goes to stderr (Kody, #1190).
    progress_out = sys.stderr if (args.as_json or args.ready_only) else sys.stdout

    print(f"{Colors.CYAN}🔍 Parsing codebase...{Colors.RESET}", file=progress_out)
    codebase = ParsedCodebase(ROOT)
    codebase.load()
    print(
        f"  {len(codebase.production)} production files, "
        f"{len(codebase.tests)} test files parsed"
        + (
            f", {Colors.RED}{len(codebase.syntax_errors)} unparseable{Colors.RESET}"
            if codebase.syntax_errors
            else ""
        ),
        file=progress_out,
    )

    # blocked_by anchors: one read, shared by every examined tier's audit. A
    # missing file raises here and the run aborts — never "zero pointers".
    headings = load_deferred_work_headings(DEFERRED_WORK)

    findings: list[Finding] = []
    # (tier, that tier's findings) in report order — what --ready filters.
    examined: list[tuple[str, list[Finding]]] = []
    usage: EventUsage | None = None
    methods: MethodAnalysis | None = None
    embedding: EmbeddingMapAnalysis | None = None

    if check_events:
        universe = EventUniverse(codebase)
        universe.build()
        usage = EventUsageCollector(universe, codebase).collect()
        event_findings, exempted = analyze_events(universe, usage)
        event_findings.extend(audit_blocked_by("PLANNED_EVENTS", PLANNED_EVENTS, headings))
        findings.extend(event_findings)
        examined.append(("PLANNED_EVENTS", event_findings))
        if full_report:
            print_event_report(universe, usage, event_findings, exempted, args.verbose)

    if check_methods:
        print(
            f"{Colors.CYAN}🔍 Running vulture (liveness engine)...{Colors.RESET}",
            file=progress_out,
        )
        methods = analyze_methods(codebase, run_vulture(ROOT))
        methods.findings.extend(audit_blocked_by("PLANNED_METHODS", PLANNED_METHODS, headings))
        findings.extend(methods.findings)
        examined.append(("PLANNED_METHODS", methods.findings))
        if full_report:
            print_method_report(methods, args.verbose)

    # The prompt-template and embedding-map backlogs ride the FULL report only
    # — the scoped --events-only / --methods-only modes isolate their own
    # analysis.
    if check_events and check_methods:
        template_findings = analyze_planned_templates(codebase)
        template_findings.extend(audit_blocked_by("PLANNED_TEMPLATES", PLANNED_TEMPLATES, headings))
        findings.extend(template_findings)
        examined.append(("PLANNED_TEMPLATES", template_findings))
        if full_report:
            print_template_report(template_findings)

        embedding = analyze_planned_embedding_maps(codebase)
        embedding.findings.extend(
            audit_blocked_by("PLANNED_EMBEDDING_MAPS", PLANNED_EMBEDDING_MAPS, headings)
        )
        findings.extend(embedding.findings)
        examined.append(("PLANNED_EMBEDDING_MAPS", embedding.findings))
        if full_report:
            print_embedding_map_report(embedding)

    # Aging summaries follow the same scoping as the analyses: each mode
    # reports only the registries it examined (templates and embedding maps
    # ride the full report, mirroring the gate above).
    aging: list[PlannedAging] = []
    if check_events:
        aging.append(summarize_planned_aging("PLANNED_EVENTS", PLANNED_EVENTS))
    if check_methods:
        aging.append(summarize_planned_aging("PLANNED_METHODS", PLANNED_METHODS))
    if check_events and check_methods:
        aging.append(summarize_planned_aging("PLANNED_TEMPLATES", PLANNED_TEMPLATES))
        aging.append(summarize_planned_aging("PLANNED_EMBEDDING_MAPS", PLANNED_EMBEDDING_MAPS))

    if args.as_json:
        print(json.dumps(json_document(findings, aging), indent=2))
    else:
        if args.ready_only:
            print_ready_report(examined)
        print_planned_aging(aging)
        if full_report:
            print_limitations(codebase, usage, methods, embedding)
        print_summary(findings, [tier.removeprefix("PLANNED_").lower() for tier, _ in examined])

    if args.check:
        return 1 if gate_fails(findings) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
