---
title: Core Architecture Map — SKUEL in Plain English
updated: 2026-12-21
status: current
category: architecture
tags:
- architecture
- mental-model
- core
- onboarding
related:
- SEVEN_SUBSYSTEMS
- THREE_LAYER_LENS
- ENTITY_TYPE_ARCHITECTURE
- LEARNING_LOOP_ARCHITECTURE
- JOURNALS_DOMAIN_ARCHITECTURE
- ADR-054-user-entry-unified-submissions
- ADR-088-submit-and-share
- ADR-091-one-door-for-curriculum
---

# SKUEL Core Architecture Map

This is the single front-door map of SKUEL's core design. It states what the system **is** in plain English, anchors every part to the live codebase, and marks what is deliberately secondary or later.

## Design Stance

- **Conceptual integrity over cleverness:** Parts belong together and express one consistent idea of what SKUEL is. A good abstraction reduces what you need to think about; a poor abstraction increases it.
- **Close to the stack:** FastHTML, HTTP, HTML, Neo4j, and native parameterized Cypher.
- **Stable structure, varied content:** A file about yoga, communication, or household responsibility produces different activities, yet the underlying structure stays recognizable.
- **Self-directed, pull-based learning:** Learners pull knowledge, activities, and sharing rather than having them pushed. Personal work is private by default; sharing never means making everything public.

---

## The Five Core Pillars

```
1. Files & Knowledge Graph     Markdown + YAML  ──▶  Neo4j (Ku, Learning Step, Exercise, Templates)
           │
           ▼
2. Activity Domains (7)        Tasks · Events · Goals · Habits · Choices · Principles · Journals
           │                   (created by the user, or spawned from a Learning Step's templates)
           ▼
3. Entry Capture (UserEntry)   One universal entry type receiving reflections, notes, and turn-ins
           │
           ▼
4. Learning Step & Loop        Learning Step (PathStep) anchors:
                               Exercise ──▶ UserEntry ──▶ EntryReport ──▶ RevisedExercise ──▶ ...
           │
           ▼
5. Sharing                     Submit (private feedback request — teacher or AI)
                               Share  (opt-in visibility to people or groups)
```

---

### 1. Files & Knowledge Graph

Markdown files with YAML frontmatter enter Neo4j through the unified ingestion pipeline (`UnifiedIngestionService` in `core/services/ingestion/`). The YAML frontmatter defines graph properties and edges and aligns with how SKUEL searches content.

Curriculum has **one authoring door**: the content vault (`POST /api/vault/sync/content` or `./dev vault-sync --vault content`). The app reads curriculum and records learner engagement; it does not author curriculum ([ADR-091](../decisions/ADR-091-one-door-for-curriculum.md)).

Knowledge in the vault splits into two complementary levels:

| Level | Code Name & UID | Role |
|-------|-----------------|------|
| **Ku** (atom) | `Ku` (`EntityType.KU`, `ku.{ns}.{slug}`) | A single definable concept, state, principle, or practice — small enough to appear across many Learning Steps. |
| **Learning Step** (composed unit) | `PathStep` (`EntityType.PATH_STEP`, `ps.{ns}.{slug}`) | The primary curriculum content unit. Composes atomic `Ku`s into coherent material, attaches Activity Templates, and anchors Exercises. |

See [CURRICULUM_GROUPING_PATTERNS.md](CURRICULUM_GROUPING_PATTERNS.md) and [UNIFIED_INGESTION_GUIDE.md](../patterns/UNIFIED_INGESTION_GUIDE.md).

---

### 2. Activity Domains

Conceptually, SKUEL has **seven Activity Domains** covering a person's lived practice:

1. **Tasks** — work to be done (`EntityType.TASK`)
2. **Events** — time commitments to keep (`EntityType.EVENT`)
3. **Goals** — outcomes to achieve (`EntityType.GOAL`)
4. **Habits** — recurring behaviors to build (`EntityType.HABIT`)
5. **Choices** — decisions to make (`EntityType.CHOICE`)
6. **Principles** — values to embody (`EntityType.PRINCIPLE`)
7. **Journals** — open capture for thoughts, reflections, and raw material

#### How Activities enter the graph
- **The 6 structured Activity Domains** (`Task`, `Goal`, `Habit`, `Event`, `Choice`, `Principle`) share common service, route, and ownership infrastructure (`UserOwnedEntity`). A user creates them directly in the UI, syncs structured activity files (`type: task`, `type: goal`, etc.) directly from a personal vault (refused by the content vault), extracts them from vault-ingested notes configured with `pipeline: extract_activities` via checkboxes / `@context(...)` lines, or receives spawned instances (each stamped with `source_path_step_uid`) when engaging a Learning Step's **Activity Templates** (`TaskTemplate`, `GoalTemplate`, `HabitTemplate`, `EventTemplate`, `ChoiceTemplate`, `PrincipleTemplate`).
- **Journals (7th Activity Domain)** is an intentionally open, flexible capture domain: a means to capture information that is often later refined, re-categorized, reformatted, or reconstructed. In current code, Journals has **two core capture forms** plus **one optional AI reflection workshop** layered on top:
  - **Periodic notes** *(Core capture — Tasks+ sidebar → Journal, `/journals/daily`)*: daily, weekly, monthly, quarterly, and yearly notes stored in Neo4j as `UserEntry` nodes identified by `metadata["entry_kind"]`. Opening `/journals/daily` creates a new note with `pipeline=none` when none exists yet; saving in-app updates text without changing the existing pipeline or running activity extraction (an already-synced non-private `extract_activities` note keeps its pipeline and can still refresh its embedding on save). Vault-ingested periodic notes configured with `pipeline: extract_activities` parse checkboxes and `@context(...)` lines into real Activity nodes with `EXTRACTED_FROM` provenance.
  - **Audio / file journal transcription** *(Core capture — Submissions sidebar → Journal, `/submissions/journal`, and `/journals` upload panel → `POST /journals/upload`)*: zero-persistence processing (`ProcessingMode`, [ADR-073](../decisions/ADR-073-journals-zero-persistence-vault-memory.md)) that transcribes and structures uploaded files flat into local `je_out/` without storing a `UserEntry` in Neo4j.
  - **AI reflection discussions** *(Optional workshop — `/journals`, direct URL → `POST /journals/start`)*: open, user-led AI reflection sessions layered on top of core capture; ephemeral in the browser until the user explicitly saves them as an owner-private `:ConversationSession` (never written into `UserEntry` or the understanding channel, [ADR-078](../decisions/ADR-078-discussion-sessions-stored-not-understood.md)).

See [JOURNALS_DOMAIN_ARCHITECTURE.md](JOURNALS_DOMAIN_ARCHITECTURE.md), [DSL_USAGE_GUIDE.md](../dsl/DSL_USAGE_GUIDE.md), and [ADR-054 § Journals Storage Clarification](../decisions/ADR-054-user-entry-unified-submissions.md#journals-storage-clarification-2026-12-11).

---

### 3. Entry Capture & Reflection — `UserEntry`

An entry is something received; receiving and handling entries is the capability. A submission records some aspect of a user's life — what happened, what was noticed, what choices were available, what followed, or what remains uncertain.

> **Guiding distinction:** Submitting is not the same as doing, and logging is not the same as learning. SKUEL treats records as artifacts for reflection, feedback, continuity, and tracking — never as a substitute for lived practice.

SKUEL uses **one universal type**, `UserEntry` (`EntityType.USER_ENTRY`, `core/models/user_entry/user_entry.py`), across all stored user-authored entries. What a `UserEntry` is doing is determined by its `pipeline`, graph edges, and metadata:

| Role | How the code identifies it | Purpose |
|------|----------------------------|---------|
| **Exercise turn-in** | `FULFILLS_EXERCISE {revision}` edge and `turn_in_exercise_uid` snapshot (survives exercise deletion), across pipelines (`teacher_review`, `llm_summary`, `none`) | Performed response to an Exercise in the Learning Loop |
| **Living vault draft** | `metadata["vault_file_path"]` (optional `fulfills_exercise_uid` intent) | Editable Obsidian note synced from a personal vault |
| **Frozen submission copy** | `submitted_from_uid` + `submission_fingerprint` | Immutable copy filed when a vault note sets `status: submitted`; submits or shares according to `audience:` (omitting `audience:` defaults to `teachers` — the exercise's teacher or the learner's group teachers — and fails if none is reachable) |
| **Periodic note (Journal)** | `metadata["entry_kind"]` in `{daily, weekly, monthly, quarterly, yearly}` | Time-anchored journal note; newly created in-app `/journals/daily` notes default to `pipeline=none` and saving in-app updates text without running extraction (preserving any existing pipeline), while vault-ingested notes with `pipeline=extract_activities` extract real Activity nodes |
| **Personal knowledge note** | `pipeline=knowledge` | Developed notes in the personal vault's `knowledge/` doorway; non-private notes (`private: false`) are eligible for embedding and vector-grounding to `Ku`s (`private: true` opts out of embedding and grounding — retracting vectors and inferred links on re-sync — and prevents new shares) |
| **Audio / text transform** | `pipeline=transcribe`, `transcribe_and_structure`, `llm_summary` (and reserved `reference`) | File/audio processing pipelines |

---

### 4. Learning Step & Learning Loop

#### Learning Step (`PathStep` in code)
A **Learning Step** (`EntityType.PATH_STEP`, `core/models/pathways/path_step.py`) is the composed teaching unit. It:
- composes atomic `Ku`s into coherent study material (`USES_KU`, `CONTAINS_KNOWLEDGE`, `TRAINS_KU`);
- attaches **Activity Templates** (`HAS_*_TEMPLATE`) that spawn user-owned Activities when a learner engages the step;
- anchors **Exercises** via `(PathStep)-[:HAS_EXERCISE]->(Exercise)`.

#### The Four-Phase Learning Loop
Four entities form the Learning Loop around a Learning Step:

| Phase | Conceptual Role | Layer | Code EntityType | Graph Connection |
|-------|-----------------|-------|-----------------|------------------|
| 1. **Exercise** | Designed object (`#designed_object`) | Curriculum | `EntityType.EXERCISE` | `(PathStep)-[:HAS_EXERCISE]->(Exercise)` and `(Exercise)-[:REVIEWED_BY]->(User)` |
| 2. **UserEntry** *(Exercise Submission)* | Performed object (`#performed_object`) | User Action | `EntityType.USER_ENTRY` | `(UserEntry)-[:FULFILLS_EXERCISE {revision}]->(Exercise)` |
| 3. **EntryReport** *(Exercise Report)* | Interpreted object (`#interpreted_object`) | Feedback / Intelligence | `EntityType.ENTRY_REPORT` | `(EntryReport)-[:REPORT_FOR]->(UserEntry)` |
| 4. **RevisedExercise** | Adapted object (`#adapted_object`) | Hybrid: Feedback → Curriculum | `EntityType.REVISED_EXERCISE` | `(RevisedExercise)-[:RESPONDS_TO_REPORT]->(EntryReport)` and `[:REVISES_EXERCISE]->(Exercise)` |

`RevisedExercise` is the deliberate hybrid that closes the loop: it is teacher-owned (`UserOwnedEntity`), addressed to one student (`student_uid`), and carries an internal structured feedback layer (`feedback_points: tuple[FeedbackPoint, ...]` with `FeedbackCategory` + detail, alongside `instructions`, `context_notes`, and `revision_rationale`) that returns feedback into curriculum for the next `UserEntry`.

See [LEARNING_LOOP_ARCHITECTURE.md](LEARNING_LOOP_ARCHITECTURE.md).

---

### 5. Sharing — Learning Enters Relationship

Sharing is core infrastructure governed by two separate verbs and graph edge families that never cross ([ADR-088](../decisions/ADR-088-submit-and-share.md)):

| Verb | Meaning | Graph Edges | Who Reads It |
|------|---------|-------------|--------------|
| **Submit** | Ask for private feedback (teacher or AI) | Teacher branch (`pipeline=teacher_review`): `SUBMITTED_TO_TEACHER` (the exercise's `REVIEWED_BY` teacher) or `SUBMITTED_TO_GROUP`; AI branch (`llm_summary` / self-serve report): no teacher-request edge | Teacher branch: only the named teacher or the group's owning teachers (review queue); AI branch: owner only |
| **Share** | Let others read your work | `SHARES_WITH` (person) or `SHARED_WITH_GROUP` (group) | Named recipients, plus members and owners (`MEMBER_OF` or `OWNS`) of an active group (`/profile/shared`, `/groups`) |

- **Links are the single record of access:** A share link alone grants read access (showing the artifact, never teacher feedback or verdicts).
- **Private by default:** `Visibility` has two values — `PRIVATE` and `PUBLIC` (public portfolios are not yet wired). Revoking a share (`Your wall` on `/profile/shared`) removes the share link and never touches a feedback request.

See [SHARING_PATTERNS.md](../patterns/SHARING_PATTERNS.md).

---

## Secondary / Later (Parked Outside the Core)

Everything below exists in the repository and moves with the core, but is **intentionally outside the current clarity priority** until the five core pillars above are mature:

| Area | Code Footprint / Types | Current Status |
|------|------------------------|----------------|
| **Learning Path** | `EntityType.LEARNING_PATH` (`lp.*`), `core/services/lp/` | Sequences multiple Learning Steps; work in progress |
| **Life Path** | `EntityType.LIFE_PATH`, `core/services/lifepath/` | Long-horizon alignment destination; work in progress |
| **Askesis** | Cross-cutting (`core/services/askesis/`, `core/services/zpd/`) | ZPD-aware AI companion built atop `UserContext`; deferred priority |
| **UserContext & Analytics** | `core/services/user/`, `core/services/analytics/`, `EntityType.ACTIVITY_REPORT` | Cross-cutting state aggregation and time-window activity rollups |
| **Forms, Resources & Audit** | `FormTemplate`, `FormSubmission`, `Resource`, `Interaction` | Supporting form definitions, curated external references, and submission audit records |
| **Search** | Cross-cutting `SearchRouter` (`core/orchestrator/search_router.py`) | Unified search across the 12 searchable domains |
| **Supporting Non-Entity Systems** | `NonEntityDomain`: `GROUP`, `CALENDAR`, `FINANCE`, `LEARNING` (DSL context modifier) | Groups (sharing container), Calendar timeline, Firefly III finance sidecar (admin-only), DSL learning modifier |

---

## Vocabulary Bridge (Plain English ↔ Code)

Use this table whenever plain-English discussion meets code identifiers:

| Plain-English Concept | Current Code Identifier(s) |
|-----------------------|----------------------------|
| Learning Step (`Ls`) | `PathStep`, `EntityType.PATH_STEP`, `ps.*`, `PsService` |
| Exercise Submission | `UserEntry` (`EntityType.USER_ENTRY`) identified by `FULFILLS_EXERCISE` edge or `turn_in_exercise_uid` snapshot (which survives exercise deletion) |
| Exercise Report | `EntryReport` (`EntityType.ENTRY_REPORT`) with `REPORT_FOR` edge |
| Activity assigned by a Learning Step | `{Task,Goal,Habit,Event,Choice,Principle}Template` → spawns Activity with `source_path_step_uid` |
| Journals (7th Activity Domain) | Core capture: Periodic notes (`UserEntry` + `metadata["entry_kind"]`, `/journals/daily`) and zero-persistence audio/file transcription (`ProcessingMode`, `/submissions/journal` → `je_out/`); Optional workshop: AI reflection discussions (`/journals`, ephemeral until saved to `:ConversationSession`) |
| Sharing & Feedback Requests | `UnifiedSharingService`, `EntrySharingService`, `/profile/shared`, `/groups` |

---

## Companion Architecture Docs

This document is the **entry map**. Use the companion references when you need full detail:

| Doc | Question It Answers |
|-----|---------------------|
| **This doc** | *What are SKUEL's five core pillars, and what is parked for later?* |
| [ENTITY_TYPE_ARCHITECTURE.md](ENTITY_TYPE_ARCHITECTURE.md) | *What are all 25 `EntityType`s, their class hierarchy, and behavioral traits?* |
| [SEVEN_SUBSYSTEMS.md](SEVEN_SUBSYSTEMS.md) | *How do all 25 types roll up into functional subsystems and the MVP matrix?* |
| [THREE_LAYER_LENS.md](THREE_LAYER_LENS.md) | *How does information flow across Curriculum → Action → Feedback?* |
| [LEARNING_LOOP_ARCHITECTURE.md](LEARNING_LOOP_ARCHITECTURE.md) | *How does the four-phase loop work end-to-end in code and Cypher?* |
