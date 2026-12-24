---
title: PrerequisiteChecker & the Learning-Requirements Lens
updated: 2026-12-24
category: patterns
related_docs:
  - /docs/intelligence/GOALS_INTELLIGENCE.md
  - /docs/intelligence/TASKS_INTELLIGENCE.md
  - /docs/patterns/CONTEXT_FIRST_RELATIONSHIP_PATTERN.md
---

# PrerequisiteChecker & the Learning-Requirements Lens

**Core Principle:** "One mastery split, surfaced two ways — readiness and the rich payload come from the same source."

`PrerequisiteChecker` (`core/services/infrastructure/prerequisite_checker.py`) is the single
source of mastery-gap truth. It answers "is the user ready?" (a score + blocking reasons) and
feeds the richer "what does the user still need to learn?" display payload. Both are computed
from the same `check_prerequisites` split, so they never disagree (PR #254, #255).

## When a prerequisite is met

| Prerequisite | Met when |
|--------------|----------|
| a required Ku | the learner has mastered it: its uid is in `context.mastered_knowledge_uids`, the Kus the learner holds a `MASTERED` edge to |
| a required task | its uid is in `context.completed_task_uids` |

**What a task's prerequisites are.** The Kus it requires (`REQUIRES_KNOWLEDGE` to a Ku) and
the tasks it depends on (`DEPENDS_ON`). The Kus a task applies (`APPLIES_KNOWLEDGE`) are what
it practises: applying knowledge is how a learner comes to master it, so no reader counts an
applied Ku as a prerequisite and none withholds a task for one. The daily plan's task read
(`TasksPlanningService.get_actionable_tasks_for_user`) takes both lists from the task's row in
the rich context (`graph_context["required_knowledge"]`, `graph_context["dependencies"]`):
a required edge is read to a Ku the learner can open, at or over the confidence floor
(`KnowledgeLinkConfidence.FLOOR`); an edge to a draft, to another user's node or to a
PathStep is not read, and nothing is rolled down from a step to its Kus.

The score on an edge says how well the learner knows a Ku, never whether a prerequisite is
met. A Ku mastered at 0.4 is met; a Ku in study at 0.9 is not; a Ku holding both edges is met
(`core/models/pathways/knowledge_standing.py`). The check reads no score, so it answers the
same at both depths of the user context, and a blocking reason quotes no percentage.

**Readiness** is the share of the prerequisites met. A thing is ready when that share reaches
`PrerequisiteReadiness.SHARE_MET_WHEN_READY` (0.7, `core/constants.py`). The share is one
constant and no caller sets it: `PrerequisiteResult.is_ready`, `ContextualTask.can_start`,
`ContextualEntity.is_ready`'s default, `ContextualExercise.is_ready` and the daily plan's task
read all read it.

The other readers that decide "met" hold the same rule: `ContextualKnowledge.prerequisites_met`
(every prerequisite in the mastered set), `ExerciseService`'s prerequisite reading of an
exercise (`blocking_kus` are the required Kus outside the set), the staged
`UnifiedRelationshipService.get_blocked_for_user`, and the staged
`PsGraphService.analyze_knowledge_gaps`, which holds no context and reads the learner's edges
themselves (completed is the `MASTERED` edge).

## `check_prerequisites` → `PrerequisiteResult`

```python
result = PrerequisiteChecker.check_prerequisites(
    required_knowledge_uids=["ku.python"],
    required_task_uids=["task.setup"],
    context=user_context,
)
```

`PrerequisiteResult` is a frozen dataclass:

| Field | Type | Meaning |
|-------|------|---------|
| `score` | `float` | 0.0–1.0 — the share of prerequisites met |
| `is_ready` | `bool` | `score >= PrerequisiteReadiness.SHARE_MET_WHEN_READY` |
| `missing_knowledge` | `tuple[str, ...]` | KU UIDs not yet mastered |
| `missing_tasks` | `tuple[str, ...]` | task UIDs not yet completed |
| `blocking_reasons` | `tuple[str, ...]` | human-readable, capped (default 3): `Missing knowledge: {uid}`, `Incomplete prerequisite: {uid}` |

`check_prerequisites()` returns its `PrerequisiteResult` directly; there is no
Result-returning wrapper around it. Creation-time prerequisite gates live in the
context doors (`create_task_with_context` and siblings), which check UserContext
sets directly and then create through the domain's core primitive.

## `build_learning_requirements` → `LearningRequirements`

The rich display payload, shared by the two domains that carry a `REQUIRES_KNOWLEDGE` edge
(**Tasks** and **Goals**):

```python
from core.services.infrastructure.prerequisite_checker import build_learning_requirements

reqs = build_learning_requirements(
    required_knowledge_uids=[...],   # KU UIDs the entity requires
    learning_path_uids=[...],        # LPs that cover them
    context=user_context,            # or None when mastery is unknown
)
```

The mastery split is `check_prerequisites`' own, so `mastered_knowledge` holds the requirements
the user has mastered, `knowledge_gaps` the rest, and `ready_to_start` is true when no gap is
left. When `context is None` (no user in scope) every requirement is treated as an open gap.

`LearningRequirements` is a `TypedDict` with three JSON-safe blocks:

- **`knowledge_requirements`** (`KnowledgeRequirementsBlock`): `required_knowledge`,
  `mastered_knowledge`, `knowledge_gaps` (each `list[dict[str, str]]`), `total_required`,
  `total_mastered`, `mastery_percentage`.
- **`learning_paths`** (`LearningPathsBlock`): `available_paths`, `recommended_path`,
  `estimated_learning_time` (hours — `LEARNING_HOURS_PER_KNOWLEDGE_AREA = 2` per unmet area).
- **`learning_analysis`** (`LearningAnalysisBlock`): `ready_to_start`, `has_prerequisites`,
  `learning_in_progress`, `knowledge_complete` (booleans).

## Where it surfaces

- `ContextualGoal` / `ContextualTask` (`core/models/context_types.py`) carry a
  `learning_requirements: LearningRequirements | None` field, built from `build_learning_requirements`.
  Their `blocking_reasons` / `learning_gaps` come from the same `check_prerequisites` call (this
  replaced the inline `_compute_readiness` / `_compute_blocking_reasons` helpers, now deleted).
  `can_start` tracks the **effective** readiness (`readiness >=
  PrerequisiteReadiness.SHARE_MET_WHEN_READY`, honouring a `readiness_override`) — not
  `check.is_ready`.
- `GoalsIntelligenceService.get_goal_learning_requirements(uid, ..., user_context=None)` returns the
  three blocks for a single goal.
- **UI note:** the former profile-overview renderer (`_goal_focus_section` in
  the since-deleted profile `overview.py` module) was removed 2026-07-05 with the dead overview surface — the
  `learning_requirements` payload currently has no UI renderer; it reaches consumers via
  `to_dict` / programmatic access. **Goals only** by design — actionable tasks are pre-filtered
  to ready in the planning service, so a task line would be inert. The Task field is still
  populated (for non-prefiltered consumers + `to_dict`).

**See:** [GOALS_INTELLIGENCE.md](../intelligence/GOALS_INTELLIGENCE.md),
[TASKS_INTELLIGENCE.md](../intelligence/TASKS_INTELLIGENCE.md),
[CONTEXT_FIRST_RELATIONSHIP_PATTERN.md](CONTEXT_FIRST_RELATIONSHIP_PATTERN.md).
