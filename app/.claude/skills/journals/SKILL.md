---
name: journals
description: >
  Implementation guide for SKUEL's Journals domain (7th conceptual Activity Domain):
  Periodic Notes (UserEntry), Audio/File Transcription (zero-persistence je_out/ via
  ProcessingMode), and the optional AI Reflection Workshop (typed discussion + FOUNDER
  three-stage DNWF). Use when working with periodic notes, JournalService,
  JournalBatchService, instruction_loader, JournalMode, or integrating journals with
  UserContext or Askesis. Keywords: journals, periodic notes, DNWF, Scribe, Thought
  Partner, What Is Related, JournalMode, JournalService, run_stage1, run_stage2, run_stage3.
allowed-tools: Read, Grep, Glob
---

# Journals: Implementation Guide

> "An open, flexible capture space for raw material — thoughts, periodic notes, and voice recordings — later refined, re-categorized, reformatted, or reconstructed."

Conceptually, **Journals is SKUEL's 7th Activity Domain**. It has **two core capture forms**
plus **one optional AI reflection workshop** layered on top:

1. **Periodic Notes (Core capture):** `/journals/daily` (Tasks+ sidebar → **Journal**),
   `/journals/{kind}/...`, `/journals/{entry_uid}` — stored in Neo4j as `UserEntry`
   (`metadata["entry_kind"]` in `PERIODIC_NOTE_KINDS`; in-app stubs use `Pipeline.NONE`,
   while vault-synced `periodic_notes/` use their authored `pipeline:` frontmatter —
   `Pipeline.EXTRACT_ACTIVITIES` extracts activities, whereas `pipeline: none` or
   `knowledge` syncs without extraction).
2. **Audio / File Transcription (Core capture):** `/submissions/journal` (Submissions sidebar
   → **Journal**) and `/journals` right panel both post browser-selected files (including
   browser-selected folders) to `POST /journals/upload`; `POST /journals/folder-process` is
   a separate backend-only batch endpoint over the caller's own `je_in/` directory (not wired
   to either capture form). Both run the zero-persistence `JournalBatchService` with
   `ProcessingMode`, writing flat `.txt` / `_out.md` files to the caller's own `je_out/`
   (ADR-073; never writes `UserEntry`). Each account's `je_*` folders sit in its own personal
   vault — `JournalBatchService.folders_for(user_uid)` through `VaultRegistry.admit`, the one
   resolution point, which names the root directory it admitted (device and inode): a request
   holds the root only as that directory and compares it again at every place check
   (`VaultRegistry.admitted_root`); never compute a `je_*` path in a route. An account with no vault directory,
   one whose vault root the registry refuses (a linked member directory, or a root sharing a
   directory with another vault's — ADR-070 amendment 2026-12-12),
   one on the `local_agent` transport, or one whose folders SKUEL cannot use (a link, not a
   directory, an unwritable `je_out` — `JournalFolders.unusable`) has no folders (`None`): single-file uploads only,
   shown inline with no file written; batch and folder runs refused (architecture doc §7).
   A request then **holds** the folders (`JournalBatchService.hold` → `HeldJournalFolders`,
   over `core/utils/held_folder.py`): every list, read and write goes through the folders
   opened at its check, never a path — pass the held folders to `run_batch`, `compile_text`,
   `write_output` and `transcribe_batch`, and never reopen a `je_*` folder by name. The
   transcription port takes bytes (`transcribe(audio, audio_name)`). A new output is `0600`.
3. **AI Reflection Workshop (Optional, layered on top):** `/journals` (direct URL) — open,
   user-led **discussion** on typed text (`POST /journals/start` → `run_discussion`) and
   FOUNDER's three-stage **DNWF** (Scribe → Thought Partner → What Is Related) on the
   file/audio path. Ephemeral until the user presses *Save this chat* (`POST /journals/save`
   → owner-private `:ConversationSession`, never `UserEntry`, never understood; ADR-078).

The reference tables below cover `JournalService` and the AI workshop / batch processing layer.

---

## Orientation

| Stage / Mode | Method | Prompt source | Max tokens |
|---|---|---|---|
| Stage 1 — Scribe | `run_stage1(raw_entry, user_uid)` | `data/instructions/dnwf 1.md` | 4000 |
| Stage 2 — Thought Partner | `run_stage2(raw_entry, scribe_output, review_notes, user_uid)` | 4 instruction files + context digest | 4000 |
| Stage 3 — What Is Related | `run_stage3(raw_entry, thought_partner_output, review_notes, user_uid)` | `dnwf 1.md` + context digest | 3000 |
| Compiled (file upload) | `run_compiled(raw_entry, user_uid, summon_canon=False, summon_vault=False)` | Chains stage1 → stage2 → stage3; returns single markdown doc. `summon_canon` / `summon_vault` carry the grounding dials (no review gate on this path) | — |
| Discussion (typed first message) | `run_discussion(raw_entry, user_uid, mode=None, summon_canon=False, summon_vault=False, canon_book_uids=None, model=None) -> Result[JournalFollowUp]` | `discussion_system_prompt()` — companion voice, user leads, no forced headings (same family as follow-up). The **typed door** for BOTH tiers (ruling: typed = discussion; DNWF staging lives on the file/audio door). UserContext always-on; `summon_canon`/`summon_vault` are FOUNDER dials the route gates server-side. Quote-on-demand (`to_discussion_block()`); `canon_book_uids` scopes the shelf draw to the composer's checked books (C3). Returns `JournalFollowUp(text, sources)`; `StandardResponseFragment` renders the sources block | 4000 |
| Follow-up (conversation continuation) | `run_follow_up(...) -> Result[JournalFollowUp]` (`…, mode, summon_canon=False, summon_vault=False, canon_book_uids=None, model=None`) | `follow_up_system_prompt()` — mode base + continuation directive. The **quote-on-demand** surface (ADR-076): each dial (FOUNDER-gated server-side) retrieves on `user_reply` and injects its `to_discussion_block()` (name + quote verbatim, faithfulness contract) — canon shelf and/or the user's vault-minus-private (canon P3). `canon_book_uids` carries the session's book scope forward. Returns `JournalFollowUp(text, sources)` with canon + vault sources concatenated; kind-aware clickable links in `FollowUpFragment` (Resource page / `/gradebook/{uid}`) | 4000 |
| Suggested activities (panel) | `suggest_activities(content, user_uid)` | LLM bridge (`transform_with_context`) → `@context()` lines re-rendered to checkbox DSL via `suggestion.py` (bridge tags preserved verbatim) | — |

FOUNDER stages run in sequence and are gated at the route layer (`_require_ai_founder`: the
per-user AI gate, then `journal_tier.is_founder()`).
`run_compiled()` is the batch path: file upload (`instructions_only` mode) chains all three stages
without interactive review, producing a single markdown document with all three sections.

Every user-written text a stage puts in its prompt — the note, a stage output or review notes
the client posts back, the conversation so far, the reply — is cut at
`PromptInput.DOCUMENT_MAX_CHARS` (`truncate_to_budget`, a boundary cut ending in `...`) where it
enters the prompt (`_document` in `journal_service.py`); the batch compile bounds its text and
instructions the same way. A follow-up's history is fitted first by `render_follow_up_context`
(`transcript_codec.py`): over the budget it keeps the opening turn and the newest turns, with
`(earlier turns omitted)` where the middle was left out.

---

## Core Principles

1. **Stage autonomy** — each FOUNDER stage is a self-contained LLM call. Stage 2 takes
   Stage 1's output as a user-message input, not as a system-prompt injection.

2. **Mode-invariance of stage logic** — the three FOUNDER stage functions (`stage1_system_prompt`,
   `stage2_system_prompt`, `stage3_system_prompt`) are not parameterized by JournalMode.
   `JournalMode` nudges the discussion/follow-up voice; it is not exposed as a user
   choice in the composer (no mode selector). The FOUNDER stages are always Scribe → Thought
   Partner → What Is Related regardless of mode.

3. **File-driven FOUNDER prompts** — `instruction_loader.py` loads from `data/instructions/`.
   If `dnwf 1.md` is missing, stages degrade gracefully (warning logged, empty prompt).
   The discussion/follow-up bases are a committed default FLOOR per mode
   (`_DISCUSSION_BASE_DEFAULTS` / `_FOLLOW_UP_BASE_DEFAULTS`) with an optional founder-local
   override file (`journals.discussion.{mode}.md` / `journals.follow_up.{mode}.md`, ADR-081 D1)
   — absent override → floor (silent, no log); blank override → floor.

4. **Curated projection, not a UserContext dump (ADR-081 D2)** — `_build_context_summary()`
   grounds on the canonical `UserContextBuilder.build()` (standard ~150-field depth, never
   `build_rich()`/ZPD per turn) rendered through the named projection
   `render_journal_grounding` (`grounding_projection.py`). `JOURNAL_GROUNDING_FIELDS` is the
   EXPLICIT field list — identity, active goals/tasks/habits with light relevance (progress %,
   overdue/due-today, streaks), current path steps + mastery counts — enforced by a
   recording-context unit test. UserContext supplies the relevance lens; the optional
   Goals/Tasks/Habits services supply non-terminal titles (`get_active`). Unwired
   `context_builder` or a failed build degrades to `render_journal_grounding_fallback`,
   which applies the same active-status rules before slicing six titles per domain. The digest ends with up
   to 8 vault-synced personal notes (title + 300-char snippet via
   `UserEntryService.get_vault_notes_for_context()`; notes marked `private: true` are
   excluded). Stage 1 receives no context (sparse by design — fidelity requires restraint).
   Stages 2 and 3 receive the digest. **Vault-dial de-dup (canon P3):** when the vault dial's
   semantic block actually lands (`vault.has_passages`), the digest drops the shallow note
   snippets — never both reads of one corpus; a retrieval miss keeps them (fail-soft floor:
   dial-on never grounds below dial-off).

4a. **Two grounding dials (FOUNDER, both off by default)** — `summon_canon` (curated shelf,
   ADR-076) and `summon_vault` (the user's own vault-minus-private, canon P3 / ADR-077) are
   independent flags on `run_stage2`/`run_stage3`/`run_compiled`/`run_follow_up`. Both ride
   `_maybe_summon_canon` / `_maybe_summon_vault` (fail-soft → `CanonContext.empty()`); vault
   retrieval is `CanonRetrievalService.retrieve_vault(query_text, user_uid)` — owner-scoped
   (OWNS + hard private WHERE), Stages 2/3 keyed on the raw entry, follow-up on `user_reply`.
   Both dials on → ONE merged "Drawing on" footer (`merged_attribution_footer`); follow-up
   `sources` concatenate canon + vault (`CanonSource.source_kind` drives the kind-aware link:
   Resource page vs `/gradebook/{uid}` in the shared `CanonSourcesBlock`). Routes force both
   flags off server-side for non-FOUNDERs (forgeable-flag gate, one user resolve).

5. **Privacy-first** — a discussion persists nothing by default (ADR-073) and a saved chat
   is owner-private with no sharing surface (ADR-078). No audience picker, no sharing, no
   teacher visibility. The private pipelines (`Pipeline.REFERENCE`, `TRANSCRIBE_AND_STRUCTURE`)
   refuse every share (`group:` / `user:` / `public`) in `AudienceResolver.validate`, at every
   door. A vault note is a draft and is never shared at all (R9); its authored `audience:` goes
   to the frozen copy `status: submitted` files, and a share on a private-pipeline note's copy
   is a sync error, never a silent coercion (ADR-088; a feedback request is Submit, not Share,
   and stays allowed).

6. **FULL tier and the per-user AI gate** — an AI journal endpoint requires
   `INTELLIGENCE_TIER=full` and an account whose role resolves to an AI-enabled tier
   (`_load_ai_gated_user`, fail-closed: a failed user lookup denies). Routes check both and
   return an error fragment; a route that makes a paid call checks `llm_quota_allowed` last,
   after validation.

---

## Common Patterns

### Adding a new stage response handler in a route

```python
# adapters/inbound/journals_routes.py — inside create_journals_routes(rt, services),
# where journal_service = services.journal (None under INTELLIGENCE_TIER=core)
@rt("/journals/stage1", methods=["POST"])
@csrf_protected
async def journals_stage1(request: Request, raw_entry: str, title: str = "") -> FT:
    from ui.journals import ErrorFragment, Stage1Fragment

    user_uid = require_authenticated_user(request)
    if journal_service is None:
        return ErrorFragment("Journal AI features are not available (CORE tier).")
    denial = await _require_ai_founder(user_uid)  # the per-user AI gate and FOUNDER, one lookup
    if denial is not None:
        return denial
    if not raw_entry or not raw_entry.strip():
        return ErrorFragment("Please write something before proceeding.")
    if not llm_quota_allowed(user_uid):  # after validation, right before the paid call
        return ErrorFragment(LLM_QUOTA_MESSAGE)

    result = await journal_service.run_stage1(raw_entry.strip(), user_uid)
    if result.is_error:
        logger.error("Stage 1 failed for %s: %s", user_uid, result.expect_error())
        return ErrorFragment("Stage 1 failed. Please try again.")
    return Stage1Fragment(
        raw_entry=raw_entry.strip(), title=title.strip(), scribe_output=result.value
    )
```

A stage handler stores nothing: the stage output rides back to the client in the fragment and
is posted to the next stage. Log identifiers and the error, never the entry text.

### Extending the discussion / follow-up voice with a new JournalMode

1. Add the value to `JournalMode` in `core/models/enums/user_enums.py`.
2. Add a `from_string()` alias if needed.
3. Add a floor entry (keyed by `mode.value`) to `_DISCUSSION_BASE_DEFAULTS` (first message)
   and `_FOLLOW_UP_BASE_DEFAULTS` (continuation) in `instruction_loader.py` — both dicts must
   cover every mode (unit-tested). A founder-local `journals.discussion.{mode}.md` /
   `journals.follow_up.{mode}.md` override needs no code change.
4. Optionally add a `journal_mode_addendum()` branch for upload-pipeline hints.

### Modifying Stage 2 prompt

Stage 2 composes four files via `stage2_system_prompt(context_summary)` in
`instruction_loader.py`. To change composition: add/remove a `_load(key)` call inside
`stage2_system_prompt`. To add a new file, add an entry to `_FILES` and populate
`data/instructions/` with the file.

### Enriching the grounding projection

Grounding lives in `core/services/journal/grounding_projection.py` (ADR-081 D2). To surface
a new UserContext signal in the journal prompt:

1. Add the field name to `JOURNAL_GROUNDING_FIELDS` — the explicit list is the scope-creep
   mitigation; the recording-context test fails on any undeclared read.
2. Render it inside `render_journal_grounding()` (pure function — no I/O).
3. Extend `tests/unit/services/test_journal_grounding_projection.py` for the new line.

Only if the signal needs titles the standard `build()` doesn't carry (UID-depth) does a new
domain service become a `JournalService` ctor dep, fetched in `_grounding_lines()` and wired
in `services_bootstrap/compose.py`.

---

## Anti-Patterns

**Don't hardcode prompts in routes.** All prompt logic belongs in `instruction_loader.py`.
Routes pass raw entry text and user UID to the service, nothing else.

**Don't dump UserContext into the prompt.** Grounding rides `build()` but renders ONLY the
`JOURNAL_GROUNDING_FIELDS` projection (ADR-081 D2). Serialising the whole ~150-field object
— or reading fields outside the explicit list — dilutes focus, exposes data the companion
doesn't need, and fails the recording-context guard test. Never `build_rich()`/ZPD per turn.

**Don't share journal content.** A saved chat is owner-private by design (ADR-078). Never
add a sharing picker to the journals UI; never pass a non-private audience for a
private-pipeline entry in ingestion code.

**Don't confuse EnrichmentMode templates with Journal stages.** The three templates
`journal_articulation.md`, `journal_exploration.md`, `journal_activity.md` in
`core/prompts/templates/` belong to the `EnrichmentMode` system for background
`LLM_SUMMARY` / `TRANSCRIBE_AND_STRUCTURE` processing — they are not part of
`JournalService` or `instruction_loader.py`.

---

## Cross-References

| Resource | What it covers |
|---|---|
| `docs/architecture/JOURNALS_DOMAIN_ARCHITECTURE.md` | Full domain architecture, tier comparison, privacy contract, roadmap |
| `docs/architecture/ASKESIS_PEDAGOGICAL_ARCHITECTURE.md §3` | Journals → Askesis ZPD signal pipeline (Phase 2 deferred) |
| `docs/user-guides/journal-privacy.md` | Privacy policy and enforcement commitments |
| `core/services/journal/journal_service.py` | `JournalService` — orchestrator for both tiers; `suggest_activities()` powers the panel |
| `core/services/journal/instruction_loader.py` | Prompt composition — FOUNDER stages file-driven; discussion/follow-up = committed floor + optional local override (ADR-081 D1) |
| `core/services/journal/grounding_projection.py` | The named curated rendering of `UserContextBuilder.build()` (ADR-081 D2) — `JOURNAL_GROUNDING_FIELDS` explicit list + pure `render_journal_grounding()` |
| `core/services/journal/suggestion.py` | `SuggestedActivity` + bridge-line → checkbox DSL re-render, preserving the bridge's tags verbatim (deadlines/priorities not normalised, so nothing is lost). Inert; user copies into a Periodic Note / extraction folder, never auto-created |
| `adapters/inbound/journals_routes.py` | FOUNDER tier enforcement lives here; discussions are **ephemeral by default** (ADR-078 §5) — `/journals/start` persists nothing (the transcript rides the composer client-side), and an explicit `POST /journals/save` folds it into an owner-private `:ConversationSession` + turns (ONE atomic `save_transcript` txn) for revisit/continue but **no UserEntry** (understanding-agnostic — ADR-073's wall holds); `/journals/follow-up` picks session-backed (saved) vs ephemeral-structured (`transcript_json`, every unsaved chat — both doors); the file/audio + DNWF doors share the same substrate (composer opens on the source→output pair); the file-upload path itself is fully zero-persistence (ADR-073), processing to the user's own flat `je_out/` folder via one shared batch engine; `GET /journals/{entry_uid}` is **periodic-notes-only** (`PERIODIC_NOTE_KINDS`: daily/weekly/monthly/quarterly/yearly), served inside the Tasks+ sidebar (Journal row lit; its door is the dateless `GET /journals/daily` → today's note) as the editor plus a right-hand period navigator — no planning panel; a note on a grounded pipeline (`Pipeline.grounds_knowledge`) shows its knowledge links as chips under the editor (× only on inferred ones, `EntryKnowledgeChips`); the navigator's period rail — one row per period kind, each opening that period's note and stepping to its neighbours — is the in-note door to the quarterly and yearly notes (the navbar carries no note door); `POST /journals/suggest-activities` takes reflection content in the body and returns the lazy-loaded suggestions panel; `GET /journals/je-out/{filename}` serves outputs from the caller's own `je_out/` only (one 404 for every other name) |
| `core/models/enums/user_enums.py` | `JournalTier`, `JournalMode` enum definitions |
| `core/models/enums/pipeline.py` | `Pipeline.LLM_SUMMARY` (LLM summarisation for ingestion/EXTRACT; journal upload no longer persists); `ProcessingMode` (the zero-persistence upload door's mode — deliberately NOT a `Pipeline`; the `journal` pipeline value was deleted 2026-09-02) |
| `core/services/output/instruction_resolver.py` | EnrichmentMode system (separate from Journals) |
