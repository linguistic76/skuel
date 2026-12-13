---
updated: 2026-12-13
related_skills: [journals]
---

# Journals: Domain Architecture

> "An open, flexible capture space for raw material — thoughts, periodic notes, and voice recordings — that is often later refined, re-categorized, reformatted, or reconstructed."

**Companion docs:** [CORE_ARCHITECTURE_MAP.md](CORE_ARCHITECTURE_MAP.md), [SEVEN_SUBSYSTEMS.md](SEVEN_SUBSYSTEMS.md), [user_entry.md](../domains/user_entry.md), [ASKESIS_PEDAGOGICAL_ARCHITECTURE.md](ASKESIS_PEDAGOGICAL_ARCHITECTURE.md) (§3.0 for the companion comparison), `ENUM_ARCHITECTURE.md` (`JournalTier` + `JournalMode` enum definitions)

**This doc:** what a Journal **is** in SKUEL (the 7th conceptual Activity Domain), how its two core capture forms and optional AI reflection workshop map onto routes and storage substrates, and how the AI workshop + vault privacy boundary work in code.

---

## Related Skills

For implementation guidance, see:
- [@journals](../../.claude/skills/journals/SKILL.md)

## 1. What a Journal Is — The 7th Activity Domain

Conceptually, **Journals is SKUEL's 7th Activity Domain**, sitting alongside the six structured Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles). Where the six structured domains hold already-typed commitments, a **Journal** is an intentionally open, flexible capture surface: a place to receive raw life material before deciding whether it belongs as a Task, Goal, Habit, Knowledge note, Exercise turn-in, or simply stays a private reflection.

In code, Journals does not introduce its own `EntityType` — it spans **two core capture forms** plus **one optional AI reflection workshop** layered on top, each using the storage substrate that fits its privacy contract:

| Surface | Role | URL & UI Entry Point | Storage Substrate | Pipeline / Mode | Feeds Understanding? |
|---|---|---|---|---|---|
| **Periodic Notes** *(Core capture)* | Time-anchored daily, weekly, monthly, quarterly, and yearly notes | `GET /journals/daily` (**Tasks+ sidebar → Journal**), `/journals/{kind}/...`, `/journals/{entry_uid}`, or vault `periodic_notes/` | Stored in Neo4j as `UserEntry` (`metadata["entry_kind"]` in `PERIODIC_NOTE_KINDS`) | In-app created stub: `Pipeline.NONE`; vault-synced: uses the file's authored `pipeline:` frontmatter (`Pipeline.EXTRACT_ACTIVITIES` parses checkboxes & `@context(...)` into real Activity nodes, [ADR-069](../decisions/ADR-069-extract-activities-pipeline-and-entry-report.md); `pipeline: none` or `knowledge` skips extraction) | On `INTELLIGENCE_TIER=full`, non-private `extract_activities` / `knowledge` notes are eligible for embedding & automatic grounding to published `Ku`s; `private: true` excludes the note itself from embedding/grounding (extracted Activity nodes from checkboxes still embed as ordinary activities); `Pipeline.NONE` stubs do not embed or ground |
| **Audio / File Transcription** *(Core capture)* | Turn voice recordings or raw text files into transcripts and structured Markdown | `GET /submissions/journal` (**Submissions sidebar → Journal**) and `/journals` right panel → `POST /journals/upload` *(separate backend-only `je_in/` batch endpoint: `POST /journals/folder-process`)* | **Zero Neo4j persistence** ([ADR-073](../decisions/ADR-073-journals-zero-persistence-vault-memory.md)) — writes `.txt` / `_out.md` flat to the caller's own `je_out/` folder (each account's `je_*` folders sit in its own personal vault, and an account without one writes no file; §7) (`GET /journals/je-out/{filename}`); pressing *Save this chat* on a single-file `FileOutputFragment` (or after FOUNDER audio completes Stage 3; initial `TranscriptReviewFragment` has no Save control) saves that source→output turn to `:ConversationSession` ([ADR-078](../decisions/ADR-078-discussion-sessions-stored-not-understood.md)) | `ProcessingMode` (`transcribe_only`, `transcribe_and_instructions`, `instructions_only`) — deliberately not `Pipeline` | **Never** — `je_out/` is unconditionally excluded from vault sync; to ingest refined material, place it in a `.md` note inside a doorway folder with `type: user_entry` and an explicit `pipeline:` |
| **AI Reflection Discussion** *(Optional workshop)* | Open, user-led AI reflection grounded on `UserContext` (plus FOUNDER canon/vault dials) | `GET /journals` *(direct URL; no navbar or sidebar link today)* → `POST /journals/start`, `POST /journals/follow-up`, `POST /journals/save`, `/journals/discussion/{session_id}` | Ephemeral in browser by default; pressing *Save this chat* persists an owner-private `:ConversationSession` ([ADR-078](../decisions/ADR-078-discussion-sessions-stored-not-understood.md)) — never `UserEntry` | `JournalService.run_discussion` / `run_follow_up` (`JournalMode`, `JournalTier`) | **Never** — even a saved chat stays strictly behind the understanding wall ([ADR-078](../decisions/ADR-078-discussion-sessions-stored-not-understood.md)) |

### Current UI Navigation Note

In the live navigation chrome today, **two sidebars carry a row labeled `Journal`** (same `book-open` icon):
- **Tasks+ sidebar → `Journal`** (`/ui/activities/nav.py`) opens **Periodic Notes** (`GET /journals/daily`), rendered inside the Tasks+ activity sidebar alongside Tasks, Goals, Habits, Events, Principles, and Choices.
- **Submissions sidebar → `Journal`** (`/ui/workbench/nav.py`) opens **Audio / File Upload** (`GET /submissions/journal`), rendered inside the Submissions sidebar alongside Sync, Submit, History, and Knowledge.
- The **optional AI reflection workshop** (`GET /journals`) renders a 3-column standalone layout (`JournalsLandingPage` in `/ui/journals/chat_page.py`, including a compact upload panel on the right) and is currently reached by direct URL rather than a top-bar or sidebar link.

### How Periodic Notes Work (Core Capture #1)

Periodic notes cover five nested cadences (`PERIODIC_NOTE_KINDS`: `daily`, `weekly`, `monthly`, `quarterly`, `yearly`) identified by deterministic UIDs (`periodic_note_uid(kind, user_uid, period_key)`) and `metadata["entry_kind"]` / `metadata["period_key"]`:
- **In-app creation (`ensure_periodic_note`):** opening `/journals/daily` (or any period link in the right-hand period navigator or calendar) finds or creates a `UserEntry` stub with `Pipeline.NONE` (the `private` flag unset; owner-only until explicitly shared). Editing and saving via `POST /journals/{entry_uid}/note` updates the note text without changing its pipeline or running activity extraction. In-app stubs carry no `vault_file_path`, so they are not outbound task-round-trip candidates.
- **Vault-synced periodic notes:** the `periodic_notes/` folder alone makes a note neither periodic nor piped — a vault note is a periodic note by its frontmatter `metadata.entry_kind` alone (a kind in `PERIODIC_NOTE_KINDS`; `UserEntry.is_periodic_note()` reads nothing else, so the periodic-note page and the no-inference parse contract apply to it). That kind's period field is what joins it to the calendar (`core/utils/period_keys.py`): `date: 2026-06-24`, `week_of: 2026-W26`, `month_of: 2026-06`, `quarter_of: 2026-Q2`, `year_of: 2026`. A calendar date (YAML `date`/`datetime` or quoted `YYYY-MM-DD` string) written on any of the five fields normalises to that period's canonical key (`week_of: 2026-06-22` → `2026-W26`, `quarter_of: 2026-07-01` → `2026-Q3`, `month_of: 2026-06-01` → `2026-06`, `year_of: 2026-01-01` → `2026`). With a canonical or date-normalised period, the note takes the same derived `periodic_note_uid` the in-app routes use, so the vault file and the in-app note for one period are one node; without a period field the note is still periodic but names no period, and keeps its tracker row's uid or a fresh one (`own_entry_uid`; a personal-vault file that authors a `uid:` line is refused, `vault_policy.personal_vault_refusal`). Vault ingestion reads the file's required `pipeline:` frontmatter (`pipeline: none` and `pipeline: knowledge` also sync as periodic notes without extracting checkboxes). When authored with `pipeline: extract_activities` and synced via `/submissions/sync`, ingestion creates/updates the `UserEntry` with `vault_file_path` stamped and parses checkbox / `@context(...)` lines into real Activity nodes (`EXTRACTED_FROM` provenance; see [DSL_USAGE_GUIDE.md](../dsl/DSL_USAGE_GUIDE.md)). On `INTELLIGENCE_TIER=full`, non-private notes on a grounded pipeline (`extract_activities` or `knowledge`) are eligible for embedding and automatic grounding to published `Ku`s (`KnowledgeGroundingService` searches `:Ku` only; explicit `PathStep` links are authored separately). Marking a note `private: true` keeps the note itself out of embedding, grounding, and companion retrieval, though checkbox extraction still creates ordinary Activity nodes (whose titles embed as tasks/activities on FULL tier). Saving edits in-app preserves an existing `extract_activities` pipeline and requests a fresh embedding on FULL tier (unless `private: true`).

### How Audio / File Transcription Works (Core Capture #2)

Audio and file processing (`POST /journals/upload`) is a **zero-persistence workshop** ([ADR-073](../decisions/ADR-073-journals-zero-persistence-vault-memory.md)). Both `/submissions/journal` and the compact right panel on `/journals` post browser-selected files (including browser-selected folders) to `POST /journals/upload` with a `ProcessingMode` (`transcribe_only`, `transcribe_and_instructions`, `instructions_only`); `POST /journals/folder-process` is a separate backend-only endpoint that batch-processes the caller's own `je_in/` directory and is not wired to either capture form. `JournalBatchService` transcribes audio via Deepgram and/or compiles text via LLM in memory, writing the flat deliverable to the caller's own `je_out/{stem}.txt` or `je_out/{stem}_out.md` — never creating a `UserEntry`. An account without journal folders (§7) uploads one file at a time: the forms offer no folder tab and no multi-file picker, the result is shown in the fragment and no output file is written, and a several-file upload is refused. A FOUNDER's single audio upload writes the transcript only: it hands the transcript to the review → Scribe flow, whose stage routes (`/journals/stage1-3`) return their output in the fragment and write no file, so each stage's output exists on the page alone. `journals_stage3` opens the save composer on the entry and the Stage 3 output only: a save keeps that pair, and the Scribe and Thought Partner outputs are kept nowhere unless the user copies them. Two more transcript-only endpoints sit beside these, neither wired to a capture form: `POST /api/journals/folder-transcribe` (any AI-gated user with journal folders; their own `je_in/` → `je_out/`, paths fixed server-side, 422 without folders) and the admin console's `POST /api/journals/batch-transcribe` (`/admin/batch-transcribe`; confined to server-configured staging roots `SKUEL_BATCH_TRANSCRIBE_INPUT_ROOT` / `SKUEL_BATCH_TRANSCRIBE_OUTPUT_ROOT`, defaults `data/je_inputs` → `data/je_outputs`, disjoint from all vault and curriculum roots, with no symlinks followed); both are `BatchTranscriptionService` and write no Neo4j record (see [AUDIO_TRANSCRIPTION_ARCHITECTURE.md](AUDIO_TRANSCRIPTION_ARCHITECTURE.md)). Because vault ingestion collects only `.md` / `.yaml` files (`collect_files_detailed()`) and its ingest gate sets aside a Markdown file with no `type:` field (`is_non_entity_note`), promoting material from `je_out/` into Neo4j means placing the refined content into a `.md` note inside a doorway folder (`knowledge/`, `periodic_notes/`, etc.) with YAML frontmatter declaring `type: user_entry` and an explicit `pipeline:`.

### How the Optional AI Reflection Workshop Works (Layered on Top)

The `/journals` workshop is SKUEL's second AI companion surface alongside Askesis — secondary to the two core capture forms above, and optional for everyday journaling:

- **Access & AI gating:** Any authenticated user can open `/journals` and `/submissions/journal` with no LearningPath enrollment required (unlike Askesis, which is gated on an active PathStep or LP enrollment and driven by the curriculum graph + ZPD). Running AI actions requires both `INTELLIGENCE_TIER=full` (AI reflection endpoints `/journals/start`, `/journals/follow-up`, `/journals/stage1`, `/journals/stage2`, `/journals/stage3` return an error fragment under `INTELLIGENCE_TIER=core`) **and** clearing the per-user AI subscription gate (`_load_ai_gated_user`), which is enforced on typed discussions (`POST /journals/start`, `POST /journals/follow-up`), file/audio uploads (`POST /journals/upload`, `POST /journals/folder-process`), the suggestions panel (`POST /journals/suggest-activities`), and the FOUNDER stage endpoints (`POST /journals/stage1`–`stage3`, which also require `journal_tier.is_founder()`). Periodic note viewing and editing (`/journals/daily`, `/journals/{entry_uid}`, `POST /journals/{entry_uid}/note`) require neither `INTELLIGENCE_TIER=full` nor an AI subscription.
- **Two workshop doors (discussion-first, `docs/roadmap/done/journals-discussion-first.md`):** typed text (`POST /journals/start`) opens an open, user-led **discussion** for both tiers (`run_discussion`, companion voice, no analysis template); files/audio (`POST /journals/upload`, plus backend-only `POST /journals/folder-process`) dispatch on `ProcessingMode` — `transcribe_only` writes a transcript without DNWF staging, STANDARD compiles and multi-file/folder batches run a single LLM compile pass per file, and FOUNDER's three-stage DNWF flow (Scribe → Thought-Partner → What-Is-Related) lives on single-file FOUNDER uploads (staged interactively after audio transcript review, or chained via `run_compiled` for single-file `instructions_only`), never on typed text.
- **Persistence & Privacy ([ADR-073](../decisions/ADR-073-journals-zero-persistence-vault-memory.md) + [ADR-078](../decisions/ADR-078-discussion-sessions-stored-not-understood.md)):** Private on **two independent axes** — *understanding* (never feeds SKUEL's model of you, saved or not; the vault doorway is the only channel in) and *persistence* (ephemeral by default in a client-side `transcript_json` accumulator; reaches owner-private `:ConversationSession` + turns only when the user clicks *Save this chat* via `POST /journals/save`, with no auto-save). Both workshop doors share the `transcript_json` substrate (typed opens on entry→reply; single-file `FileOutputFragment` results and FOUNDER Stage 3 `Stage3Fragment` results open on source→output — FOUNDER's initial audio `TranscriptReviewFragment` carries no Save control until Stage 3 — so *Save this chat* works from either `/journals` or `/submissions/journal`). Saved discussions are revisitable/continuable at `/journals/discussion/{session_id}`.

Sections 2–6 below detail the optional AI reflection workshop and batch processing layer.

---

## 2. Optional AI Workshop — Guidance Model

The two AI companion systems operate on structurally parallel but distinct guidance models:

```
Askesis:            LP enrollment → PsBundle (PathStep + KUs) → ZPDAssessment → GuidanceMode → response
Journals STANDARD:  (no gate)     → UserContext digest + entry → JournalMode                 → response
Journals FOUNDER:   (no gate)     → UserContext digest + entry + curriculum dev + biz dev     → 3-stage DNWF → outputs
```

**UserContext digest:** `JournalService._build_context_summary()` grounds every turn on the canonical `UserContextBuilder.build()` (~150-field standard depth, never `build_rich()`/ZPD — ADR-081 D2) rendered through the **named curated projection** `render_journal_grounding` (`core/services/journal/grounding_projection.py`). The projection's `JOURNAL_GROUNDING_FIELDS` is the explicit UserContext field list (identity; active goals/tasks/habits with light relevance — progress %, overdue/due-today, streaks; current path steps + mastery counts), unit-enforced by a recording-context test so the prompt stays a legible rendering, never an open dump. UserContext supplies the relevance lens; the optional Goals/Tasks/Habits services supply non-terminal titles (`get_active`). An unwired `context_builder` or a failed build degrades to `render_journal_grounding_fallback`, which applies the same active-status rules as `UserContext` before slicing up to six titles per domain. The digest ends with a "Personal project notes" section of up to 8 vault-synced notes (title + 300-char snippet, newest first) — `pipeline=knowledge` UserEntry nodes (developed files in the `knowledge/` doorway, shared to teach SKUEL; a consented `je_pro/` file carries the same pipeline) whose `metadata["vault_file_path"]` marks them as synced from `VAULT_ROOT` rather than created via the journals UI. `UserEntryService` is required and always present.

**JournalMode vs GuidanceMode:** JournalMode selects the companion's *function* — what the AI does with the entry. Tone is uniform across all modes. This differs from GuidanceMode in Askesis, which selects both the pedagogical register and the interaction strategy.

---

## 3. JournalMode: Three Functions

JournalMode maps to the three stages of the DNWF process. In STANDARD tier, mode selects the inline system prompt (SCRIBE / THOUGHT_PARTNER / WHAT_IS_RELATED) — it is not exposed as a user-facing selector in the upload form. In FOUNDER tier, the stages run in fixed sequence (Scribe → Thought Partner → What Is Related); mode is not a user input at any stage.

| Mode | DNWF Stage | What it does | Default? |
|---|---|---|---|
| `SCRIBE` | Stage 1 | Faithful structural record — repairs transcription, reveals structure, preserves voice and metaphor | No |
| `THOUGHT_PARTNER` | Stage 2 | Identifies patterns, tensions, contradictions, unresolved questions, and what is emerging | Yes |
| `WHAT_IS_RELATED` | Stage 3 | Maps connections to knowledge, curriculum candidates, tasks, projects, principles | No |

`THOUGHT_PARTNER` is the default because the most common journaling need is "help me see what I'm actually saying." `SCRIBE` is a precondition for the other two in the FOUNDER workflow but stands alone in STANDARD.

`JournalMode.from_string()` normalizes form-submitted values and falls back to `THOUGHT_PARTNER` on unknown input. Defined in `core/models/enums/user_enums.py`.

---

## 4. Two Tiers: STANDARD and FOUNDER

`User.journal_tier` (type `JournalTier`) determines which workflow runs. The field lives on the `User` model and is stored on the `:User` Neo4j node. Default is `STANDARD`.

| | STANDARD | FOUNDER |
|---|---|---|
| Access | All authenticated users | `User.journal_tier = FOUNDER` |
| Workflow | Single-response (one-shot) | Three-stage sequential, gated by user review between stages |
| Mode selection | JournalMode shapes the inline system prompt; not user-selectable from UI | Stages run in fixed order (Scribe → TP → WIR); mode is not a user input |
| Instruction source | Committed floor dicts in `instruction_loader.py` (`_DISCUSSION_BASE_DEFAULTS` / `_FOLLOW_UP_BASE_DEFAULTS`, per mode) + optional founder-local `data/instructions/journals.discussion.{mode}.md` / `journals.follow_up.{mode}.md` override (ADR-081 D1) | Files from `data/instructions/` |
| UserContext injection | All modes | Stage 2 and Stage 3 only (Stage 1 is context-free by design) |
| Gating enforcement | None | Route layer: `journal_tier.is_founder()` check before stage1/2/3 handlers |

The STANDARD tier's discussion/follow-up bases are a committed default floor — guaranteed present per mode, so the companion is fully operational with no file setup — with an optional founder-local override file replacing the floor when present and non-blank (ADR-081 D1: authored + refinable, never broken; a blank override degrades to the floor). The FOUNDER stage tier is file-driven because its orientation is proprietary and lives outside the codebase.

---

## 5. FOUNDER Tier: The DNWF Process

The Daily Notes Workflow (DNWF) is a three-stage process where the user reviews each stage's output before proceeding to the next.

### 5.1 Stage Prompt Composition

Each stage uses a different prompt composition:

**Stage 1 — Scribe** (`stage1_system_prompt()`):
- Loads: `dnwf 1.md` only
- Sparse by design — fidelity requires restraint. No stance, no roles, no context.

**Stage 2 — Thought Partner** (`stage2_system_prompt(context_summary)`):
- Loads: `dnwf 1.md` + `Stance + Direction.md` + `roles interventions.md` + `inline_metadata_ie_short_codes.md` + UserContext digest
- The richest stage. Stance and roles encode specific ways of engaging with what is emerging. The shortcodes file enables structured inline metadata in the output.

**Stage 3 — What Is Related** (`stage3_system_prompt(context_summary)`):
- Loads: `dnwf 1.md` + UserContext digest
- Lean by design — connection mapping needs context, not engagement stance.

The instruction files live in `data/instructions/` and are copyrighted. The loader degrades gracefully: if the primary file (`dnwf 1.md`) is missing, stages run with a reduced prompt and log a warning. No stage fails hard on missing instruction files.

### 5.2 The FOUNDER Conceptual Expansion

FOUNDER adds two dimensions that STANDARD does not have:

1. **Curriculum development awareness** — the Thought Partner and What Is Related stages operate with the awareness that insights may become KUs, PathSteps, or LearningPaths. Not every insight will; the stage exercises judgment about what has structure-bearing potential.

2. **Business development awareness** — the same stages surface business insights alongside personal ones, treating the founder's daily thinking as a source of organizational intelligence.

These two dimensions are encoded in the DNWF instruction files, not in application code. This is why FOUNDER is file-driven and STANDARD is inline-driven: the orientation is proprietary and evolves independently of the application.

The three-tier comparison:

```
Journals STANDARD:  entry + UserContext digest → JournalMode selects function → single response
Journals FOUNDER:   entry + UserContext digest + curriculum dev + biz dev → Scribe → Thought Partner → What Is Related
```

---

## 6. Service Architecture

| Component | File | Responsibility |
|---|---|---|
| `JournalService` | `core/services/journal/journal_service.py` | Orchestrates both doors. AI methods: `run_stage1/2/3`, `run_compiled`, `run_discussion`, `run_follow_up`, `suggest_activities`, `list_canon_shelf`. `run_discussion()` is the typed door (companion voice, both tiers); `run_compiled()` is the file-upload batch path: chains all three stages without review gates (its `summon_canon` flag carries the canon dial in lieu of a review-gate checkbox). `list_canon_shelf()` lists the shelved books for the discussion source picker. `suggest_activities()` runs the LLM DSL bridge over an entry to offer copyable `@context()` lines (the "Suggested activities" panel) — inert; it creates nothing. Does not persist entries — persistence and file output are handled by the calling route. |
| `instruction_loader` | `core/services/journal/instruction_loader.py` | Prompt composition. Discussion/follow-up bases = committed floor + optional `data/instructions/` override (ADR-081 D1); FOUNDER DNWF stages load from `data/instructions/`. |
| `grounding_projection` | `core/services/journal/grounding_projection.py` | The named curated rendering of `UserContextBuilder.build()` (ADR-081 D2). `JOURNAL_GROUNDING_FIELDS` = the explicit field list (scope-creep mitigation, test-enforced); `render_journal_grounding()` is a pure function joining the context's relevance lens to fetched titles. |
| `suggestion` | `core/services/journal/suggestion.py` | `SuggestedActivity` + bridge-line → checkbox DSL re-render that **preserves the bridge's tags verbatim** (the prompt teaches values the parser reads; one it cannot, such as `@when(soon)`, is kept, not dropped — the user refines it). Drops only lines that don't parse, so the panel shows paste-ready `- [ ] … @context(…)` lines. The panel is recomputed per request from the reflection **content in the POST body** (zero-persistence, ADR-073 — there is no stored entry to memoise into). The route grounds the bridge in `JournalService.active_goal_titles` and gates on `JournalService.suggestions_available` so a bridge-unavailable state (CORE tier, or FULL with no OpenAI key) renders an inert cheat-sheet pointer. |
| Routes | `adapters/inbound/journals_routes.py` | FOUNDER enforcement (`journal_tier.is_founder()`) lives at the route layer. Text-entry path: `POST /journals/start` runs AI and returns the response **inline** (`HX-Retarget` `#journal-workspace`) — **ephemeral by default** (ADR-078 §5): it persists **nothing** (the opening pair rides the composer as a structured `transcript_json` accumulator), **no `UserEntry`**, no redirect. `POST /journals/follow-up` selects one of two memory models: session-backed (a *saved* chat — reads/appends turns from Neo4j, 404-not-403 on a non-owner) or ephemeral-structured (every unsaved discussion — both doors — grows the client-side `transcript_json` via OOB swap). `POST /journals/save` is the single explicit persistence gesture — folds the ephemeral transcript into an owner-private `:ConversationSession` + turn pairs in ONE transaction (`ConversationService.save_transcript` → `ConversationBackend.save_transcript`, atomic so a concurrent read never sees a partial session), swaps the composer to its session-backed shape, and OOB-refreshes the revisit list. The file/audio + DNWF doors share this same substrate — their composer opens on the source→output pair (`FileOutputFragment` / `Stage3Fragment` carry a `transcript_json`). File-upload/`folder-process` paths process to the user's own `je_out/` folder via one shared stateless batch engine — `JournalBatchService` in `core/services/journal/journal_batch_service.py` (also no `UserEntry`; routes only parse, gate, and render its `BatchRunReport`); FOUNDER audio → transcript review → Scribe. Response fragments carry a lazy-loaded "Suggested activities" panel (`POST /journals/suggest-activities`, FULL tier) that takes the reflection **content in the body** — no stored entry to read or cache. `GET /journals/{entry_uid}` is **periodic-notes-only** (the `PERIODIC_NOTE_KINDS` ladder: daily/weekly/monthly/quarterly/yearly); any non-periodic uid → 404; the page is served inside the **Tasks+ sidebar** (`render_activity_sidebar_page`, Journal row lit — that row's door is the dateless `GET /journals/daily`, today's note) as the editor with the **period navigator** to its right: a mini month grid whose day cells and ISO-week rail open the daily and weekly notes directly, and below it the **period rail** — one row per period kind (daily → yearly) on every periodic note, each opening that period's note and stepping to its neighbours. It is the in-note door to every period, and the one prev/next mechanism (it replaced the wider-periods-only "up" ladder, #1277). A note on a grounded pipeline (`Pipeline.grounds_knowledge`: activity and knowledge notes) shows its knowledge links (`APPLIES_KNOWLEDGE` to a published Ku or PathStep) as chips under the editor — removable only when the grounding pass inferred them (`EntryKnowledgeChips`, shared with `/submissions/knowledge` and the owner's `/gradebook/{uid}`). The page carries no planning panel — the period's entities are read on the calendar views and Today (the read panel and `CalendarService.get_planning_items` were removed 2026-09-18). The top-level door is the sidebar's Journal row; the navbar carries no note door. Every door derives its URLs from `ui/journals/period_links.py`. `GET /journals/je-out/{filename}` serves `.md`/`.txt` files from the caller's own `je_out/` only (one 404 for every other name). The **discussion revisit surface** (ADR-078) lives at `/journals/discussion/{session_id}` — GET continues (rehydrate workspace from stored turns + restored source selection), `…/delete` (POST) drops the session subtree, `…/export` (GET) streams a markdown transcript, `…/rename` (POST) re-titles it; the `/journals` sidebar lists the user's owned sessions. Every op is owner-scoped (404-not-403). |
| `JournalTier`, `JournalMode` | `core/models/enums/user_enums.py` | Tier and mode enum definitions. |
| `Pipeline.LLM_SUMMARY` | `core/models/enums/pipeline.py` | Pipeline for LLM summarisation of text (used by the ingestion/EXTRACT paths; journal upload no longer persists a UserEntry). |

`JournalService` takes `LLMCallerProtocol` + `UserEntryService` (required) and `GoalsService` / `TasksService` / `HabitsService` / `UserContextBuilder` (all optional — omitting the context builder degrades grounding to the plain title digest; omitting the domain services too degrades `_build_context_summary()` toward an empty string).

---

## 7. Vault Sync Boundary: The `je_*` Folders

Each personal vault — the owner's `VAULT_ROOT` (`/home/mike/0bsidian/skuel/`) and each member vault `{SKUEL_USER_VAULTS_ROOT}/{user_uid}/` — holds its account's four `je_*` pipeline folders. Three (`je_in`/`je_out`/`je_raw`) are **never ingested by vault sync**; `je_pro/` is a **conditional doorway** since the 2026-07-11 ADR-073 amendment. Enforcement layers (all in `core/services/ingestion/config.py`, applied at the shared ingestion chokepoint — `collect_files` for directory scans and `ingest_file` for the per-file pipeline beneath them — so the reconciler and any direct `ingest_file` call honor them):

1. **Staging floor (always on):** `is_staging_path()` / `STAGING_EXCLUDED_DIRS` unconditionally excludes `je_in`/`je_out`/`je_raw` by name — pipeline artifacts, never vault content, in *any* configuration (including a single-vault fallback where no allowlist is built). This keeps the guarantee that `je_out` transcripts never auto-sync.
2. **Privacy wall (fail-closed `SyncAllowlist`):** on top of the floor, only the code-defined doorway folders under the vault root are ingested (`_DEFAULT_SYNC_SUBDIRS`: `periodic_notes/`, `personal_notes/`, `activity_notes/`, `knowledge/`, `je_pro/`), so anything else — templates, loose notes — is walled off too. On by default; symlink-safe; the allowlist is code-defined (not env-configurable — `SKUEL_VAULT_SYNC_ALLOWED_DIRS` was removed to prevent env shadowing); dirs must be strictly under the vault root.
3. **je_pro consent gate (per-file):** `je_pro_skip_reason()` — wired into `is_ingestible_path()` — ingests a je_pro file only with explicit `pipeline:` frontmatter and a compatible `je_use:`. A bare file stays exemplar-only (skipped with a per-file promotion hint in sync warnings). Because the gate lives in the shared predicate, **consent narrowing** (flipping to `je_use: exemplar` or dropping `pipeline:`) makes deletion reconciliation retract the stored node on the next sync.

| Folder | Role | Flow direction |
|--------|------|----------------|
| `je_in/` | Batch-transcription audio input | `POST /journals/folder-process` (backend-only; not surfaced in capture UI since the "Watch folder" tab was removed) |
| `je_out/` | Transcript and compiled output | `{stem}.txt` transcripts (`BatchTranscriptionService.transcribe_batch`, `JournalBatchService.write_output`) and `{stem}_out.md` compiled output (`JournalBatchService.write_output`) |
| `je_raw/` | Journal-processing **exemplar** input (example raw journal) | Read off disk at processing time as few-shot; **never stored** (ADR-073 §4) |
| `je_pro/` | **Dual duty**: exemplar output (paired with `je_raw/` by filename stem) AND frontmatter-gated understanding channel | Exemplar use never stored; a `pipeline:`-consented file ingests as a `UserEntry` (ADR-073 amendment); `je_use:` scopes both duties |

**Exemplar-guided processing (`je_raw`/`je_pro`, ADR-073 §4).** Matched `je_raw`↔`je_pro` pairs (by filename stem) are read *off disk at processing time* from the caller's own folders by `JournalBatchService._load_exemplars()` (none for an account without folders — the pairs are per-user, ADR-073 amendment 2026-12-12) and injected into the STANDARD journal prompt (the service's LLM compile path) as bounded few-shot examples (≤3 pairs, each truncated) — teaching the pipeline *how the user likes journals processed* (style), never facts about the user. Exemplar use is read-only and in-memory; absent/unmatched folders degrade cleanly to the no-exemplar prompt. The loader skips `je_use: understanding` files and strips YAML frontmatter from exemplar text (consent metadata is not style). `Pipeline.REFERENCE` is **reserved** for a future per-user *stored* exemplar layer and has no producer today.

The file-upload path (right panel on the `/journals` landing page) **writes the compiled AI output flat to the caller's `je_out/{stem}_out.md`** (or `{stem}.txt` for a raw transcript) and returns a download fragment — the AI response is a file, not a profile record (zero-persistence, ADR-073: no `UserEntry`). `je_out/` is the user's own local Obsidian folder; they open the `_out` file and extract what matters into their personal vault. SKUEL never auto-syncs `je_out/` content into the vault.

**Each account's folders are its own (ADR-073 amendment 2026-12-12).** `JournalBatchService.folders_for(user_uid)` is the one place a caller's `je_*` folders are found. It resolves the caller's personal vault through `VaultRegistry.resolve(VaultKind.PERSONAL, user_uid)` — the owner's `VAULT_ROOT`, any other account's `{SKUEL_USER_VAULTS_ROOT}/{user_uid}/` (ADR-070 Decision 5) — and returns the `JournalFolders` under that root, or `None` when the vault is not a directory on the server (no member vault, or an absent `VAULT_ROOT`), when the registry refuses its root — a member directory that is a link, or a root sharing a directory with another vault's, so no two accounts ever reach the same folders (ADR-070 Decision 5, amendment 2026-12-12) — or is reached through the local agent (ADR-075: the root is then a server-side staging mirror, and the agent never carries `je_in`/`je_out`/`je_raw` across, so a file written to the mirror's `je_out` would reach no device). Each `je_*` folder is a real directory of the vault or not made yet, and `je_out` can be written: a folder that is a link (into the vault or out of it) or not a directory, or a `je_out` SKUEL cannot write, means no folders (`JournalFolders.unusable`). SKUEL follows no link in the journal folders — a link would carry a read or a write somewhere else, out of the vault or into a folder the vault sync reads. A request holds the folders open from the moment it checks them (`JournalBatchService.hold` → `HeldJournalFolders`, over `HeldFolder` in `core/utils/held_folder.py`): the vault root is the directory the registry admitted — where it lands, its links resolved, and which directory it is, the device and inode its checks judged (`VaultRegistry.admit`, ADR-070 amendment 2026-12-12) — opened without following a link and only as a way in (search permission is enough), and held only when the directory opened is that one; the registry is then asked again (`VaultRegistry.admitted_root`, no descriptor built) and must admit that same directory now, so a root renamed and replaced, a link, or another vault's directory put at its name between the lookup and the open is never held — each `je_*` folder is opened inside it without following a link, and every list, read and write after that goes through the open folder (`dir_fd`), never through a name again — each file opened with `O_NOFOLLOW`, so a link is refused at the open. A folder the server cannot open — gone, a file, or shut to it — is unavailable, as if absent, so an unreadable `je_raw` blocks neither a download nor an upload, while a failure of the server's own (no descriptor left, an I/O error) is its error, never read as a missing folder; a `je_out` it may write and search but not list is held search-only and reached by name, as every output is, and only a regular file there counts as an existing transcript. A `je_in` moved since it was held, or one the server may list but not search, is refused before the quota — and a preview of either is refused too, never shown as an empty batch — and once the output folder has moved or stops taking files — or a read-only file or a folder sits at an output's name — the step that would make that output is not sent to its provider (a transcript's recording to Deepgram — not even read from `je_in` — a compiled note's text to the LLM; in a transcribe-then-compile run the recording is still transcribed): each is named as not written, and a read-only output is never replaced. A single upload whose vault went away while it was read is answered inline, reading no examples and writing no file. The root stays in place only while the registry still admits it — the same path and the same directory, asked at every place check — so a `VAULT_ROOT` link repointed during a run fails the rest of the run's writes instead of reporting them delivered. A link among the inputs or in `je_out` — a `je_out` that appeared at its name after the folders were held is scanned when the run takes it — or a folder that is a link when held, refuses a batch or folder run before anything is read or any quota is spent, as does a `je_out` the run cannot make, hold or create a file in (`HeldJournalFolders.refusal_before_a_run`). An output whose folder was moved while it was written is reported as not written. Before each read and write the held folder is checked to be still the one at its name, and its vault root with it (`HeldFolder.still_in_place`); a file whose folder was moved or replaced during the run, or whose output cannot be written, is counted as failed and named in the run's report ("the input folder changed during the run", "the output folder changed during the run", "the output could not be written", or "the server could not check the folders" when the look itself failed), and the run goes on with the rest — the check decides the report, not the safety: a read or write after it still goes through the held folder. This covers the audio too: the batch transcription service reads each audio file through the held input folder — in a worker thread, through the worker's own copy of the folder's descriptor (`HeldFolder.read_bytes_in_thread`), so a request cancelled during the read, which closes its folders without waiting for the thread, leaves the worker reading the folder it was handed and never a file a reused descriptor number names — and hands the bytes to the transcription port (`TranscriptionPort.transcribe(audio, audio_name)`), which opens no path. A linked `je_raw`/`je_pro` file is never read as an example, and a linked `je_out` file is never served. An output is staged beside its name, created `0600` in one call, and moved onto the name: a link at the name is replaced, never written through; a new output stays readable by the server's OS account only, and a rewritten one takes its old mode once its text is whole (ruled 2026-12-12). A single upload whose write is refused shows its result on the page. `POST /api/journals/folder-transcribe` holds the folders after it reads the request body, so a swap during the body wait is checked like any other; the admin `POST /api/journals/batch-transcribe` holds folders strictly inside its server-configured staging roots (`BatchStagingRoots`), disjoint from every vault and curriculum root, without following links. Every upload, folder run, exemplar read and download takes its folders from it; no route computes a path. `GET /journals/je-out/{filename}` serves a `.md`/`.txt` file only from the caller's own `je_out/`, opened through the held folder it checked and streamed from that file (`JournalBatchService.open_output`): another account's file, a malformed name and a missing file all answer the same 404 `Not found` (a failure of the server's own, such as no descriptor left, is its error, not a 404), and the answer, found or not, is `Cache-Control: private, no-store`, which the service worker honours (the same URL names a different file for each account). An account with no folders keeps single-file uploads — the result is shown in the fragment with *Save this chat*, and no output file is written — while a several-file upload, `POST /journals/folder-process` and `POST /api/journals/folder-transcribe` are refused with `NO_JOURNAL_FOLDERS_MESSAGE` (the API answers 422), and both capture forms offer one file and no folder tab. The download link is a convenience — the file already sits in the user's vault.

The `_out` suffix convention (`{stem}_out.md`) distinguishes processed output from raw input at a glance. All processing paths (single/multi upload, `transcribe_and_instructions`, `instructions_only`, `folder-process`) share one stateless batch engine and this convention.

The mode itself is `ProcessingMode` (`core/models/enums/pipeline.py`) — deliberately **not** `Pipeline`, whose near-twin members (`TRANSCRIBE`, `TRANSCRIBE_AND_STRUCTURE`, `LLM_SUMMARY`) carry persisted-`UserEntry` audience semantics this zero-persistence door has none of. Both upload doors parse it with `ProcessingMode.from_string`, which returns `None` for an unrecognised value so the request is **rejected before any Deepgram or LLM spend**; an absent field still takes the documented `transcribe_only` default.

The `je_out/` exclusion is the load-bearing one: without it, output files would be ingested as plain-text UserEntries on every vault sync.

## 8. Privacy Contract

- ⚠️ **There is no journal pipeline.** The `journal` value was deleted 2026-09-02 (ADR-073 § 3 amendment) after every role it had carried found a successor. The notes that surround journaling carry other pipelines by design — `ensure_periodic_note()` writes in-app periodic stubs as `Pipeline.NONE` (deliberately; see its docstring), a vault periodic note carries the pipeline its frontmatter authors (`extract_activities` to extract), a vault context note is `knowledge`, and a consented `je_pro/` file stores **whatever pipeline its frontmatter authors** — `je_pro_skip_reason()` gates on a pipeline being *present*, not on which one, and the guidance message recommends `knowledge` without anything coercing it. Read the pipeline off the entry; never infer it from the domain or the folder.
- `Pipeline.allows_sharing()` returns `False` for `REFERENCE` and `TRANSCRIBE_AND_STRUCTURE`. No audience picker is offered in the journals UI, and a saved chat is owner-private with no sharing surface at all (ADR-078). A vault note — `knowledge`, `extract_activities` or any other — is a **draft** and is never shared, whatever its `audience:` (ADR-088 R9): the audience applies only to the frozen copy `status: submitted` files, a `private: true` note's copy can still ask a teacher for feedback but is never shared, and neither is a `reference` note's. Nothing on a living note is ever shared, so there is nothing for a re-sync to retract (`scripts/migrations/vault_notes_are_drafts_2026_09.py` censuses that invariant).
- A saved chat is user-owned only: no teacher visibility, no group sharing, no admin read access through normal domain APIs. A synced vault note is never shared; only its frozen copy reaches an audience.
- A share on a non-shareable pipeline is refused, never coerced: `AudienceResolver.validate` refuses it at every door, and the vault door refuses a share on a `reference` note's frozen copy (the copy's own pipeline would otherwise allow it) — a sync error naming the rule.

Full policy: `docs/user-guides/journal-privacy.md`

---

## 9. Journals as ZPD Signal (Phase 2, Deferred)

The Journals domain produces the richest signal of where the user actually is — what clicked, what remains unresolved, what questions are still open. This signal is intended to feed Askesis, but the extraction pipeline is deferred.

**What is deferred:** After a journal entry is processed, a second LLM pass would extract pedagogical signals into a `JournalInsight` object:

```python
# JournalInsight — proposed shape only (no model file in the tree); extraction deferred
@dataclass(frozen=True)
class JournalInsight:
    journal_uid: str
    open_questions: list[str]        # Prime Askesis conversation starters
    concepts_mentioned: list[str]    # Concepts to link to KUs via semantic search
    struggles: list[str]             # Expressed uncertainty — scaffolding targets
    insights_crystallized: list[str] # Things that clicked — mastery signals
    related_ku_uids: list[str]       # KU links via semantic search (Phase 3)
```

**How it would surface:** `UserContext.journal_insights` — a list of recent insights read by Askesis when a conversation opens. The signal is passive, not push.

**What this is not:** Journals does not query the curriculum graph in its own processing. The connection is one-directional — journals produce signals; Askesis consumes them. The WHAT_IS_RELATED stage can surface curriculum candidates from its context-based reasoning, but it does not run a graph query to do so.

**See:** `ASKESIS_PEDAGOGICAL_ARCHITECTURE.md §3` for the Askesis side of this pipeline.

---

## 10. Roadmap

- **Richer UserContext injection** — ✅ shipped (ADR-081 D2): grounding now rides `UserContextBuilder.build()` through the curated projection (relevance-annotated goals/tasks/habits, learning journey). Further enrichment = extending `JOURNAL_GROUNDING_FIELDS` deliberately, not new plumbing.
- **WHAT_IS_RELATED + curriculum graph** — Stage 3 currently has no graph query capability. A future enhancement could let it query Neo4j for related KUs and PathSteps, making connection suggestions concrete rather than inferred.
- **ZPD signal loop** — `JournalInsight` extraction → `UserContext.journal_insights` → Askesis reads on session open. See `ASKESIS_PEDAGOGICAL_ARCHITECTURE.md §3` for the full Phase 2/3 design.
- **Per-user journal tier configuration** — `JournalTier` is designed to be extensible. The FOUNDER pilot paves the path for user-configurable journal workflow depth without code changes.

---

## 11. Cross-References

| Resource | What it covers |
|---|---|
| `ASKESIS_PEDAGOGICAL_ARCHITECTURE.md` | Askesis as sibling AI system; §3 for journals as ZPD signal source |
| `ASKESIS_HOW_IT_WORKS.md` | Askesis 10-step pipeline (contrast with journals two-step: prompt → response) |
| `ENUM_ARCHITECTURE.md` | `JournalTier` and `JournalMode` enum definitions and methods |
| `docs/user-guides/journal-privacy.md` | Full privacy policy and enforcement commitments |
| `core/services/journal/journal_service.py` | Service implementation, context summary building |
| `core/services/journal/instruction_loader.py` | Prompt composition, file loading, discussion/follow-up floor + override home (ADR-081) |
| `adapters/inbound/journals_routes.py` | Route layer, FOUNDER tier enforcement |
| `adapters/inbound/user_entry_ui.py` | Submissions sidebar Journal upload page (`GET /submissions/journal`) and legacy entry download (`GET /submit/journals/{uid}/download`) |
| `ui/activities/nav.py`, `ui/workbench/nav.py` | Sidebar doors: Tasks+ → `Journal` (`/journals/daily`, periodic notes) and Submissions → `Journal` (`/submissions/journal`, audio/file upload) |
| `core/services/journal/journal_batch_service.py` | `JournalBatchService` — the zero-persistence je_in/upload → je_out batch engine (transcribe, LLM compile, exemplar injection, output naming) |
