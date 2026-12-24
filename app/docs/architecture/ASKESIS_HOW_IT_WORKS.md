---
updated: 2026-12-24
---

# How Askesis Works

**Last Updated:** November 21, 2026 (the step choice passes over a step that does not read)

**Audience:** Anyone trying to understand what Askesis is, how its parts connect, and why it works the way it does. No code required — this is the plain-English explanation.

**Related docs:**
- `ASKESIS_ARCHITECTURE.md` — service structure, dependencies, evolution history
- `ASKESIS_PEDAGOGICAL_ARCHITECTURE.md` — ZPD theory, GuidanceMode design, journal signals
- `ASKESIS_SOCRATIC_ARCHITECTURE.md` — guided pipeline technical spec
- `ASKESIS_RAG_PIPELINE.md` — content → embedding → retrieval developer guide

---

## What Askesis Is

Askesis is SKUEL's **pedagogical companion** — the Meta-layer subsystem (ADR-055, `SEVEN_SUBSYSTEMS.md` § Sections) that sits on top of the Object and Context subsystems and interprets them. It sits across all entity types and answers two fundamental questions:

1. **"What should I work on next?"** — by synthesizing tasks, goals, habits, events, choices, principles, learning paths, and life path alignment into a single recommendation.
2. **"Help me understand this concept"** — by having a Socratic conversation grounded in the user's curriculum and Zone of Proximal Development.

Askesis is NOT a search engine, NOT a recommendation feed, and NOT a tutor that delivers answers. It asks questions that help the user discover understanding themselves.

---

## The Two Halves

Askesis has two distinct operational modes. Both require `INTELLIGENCE_TIER=full` and a real LLM + embeddings service.

### Half 1: Intelligence Synthesis

Askesis wraps eight of **the hub methods** — the nine questions `UserContextIntelligence` answers for one user from their `RichUserContext` (`UserService.get_rich_unified_context`) plus the domain services. Each wrapper builds the hub from a context and asks the hub method of the same name (method 5's wrapper is `get_daily_work_plan`); the wrappers are Askesis' door onto the hub methods, not a separate capability ([askesis-intelligence-doors.md](../roadmap/askesis-intelligence-doors.md)). They don't have conversations — they return structured data.

| Method | Question It Answers |
|--------|-------------------|
| `get_daily_work_plan()` | "What should I focus on TODAY?" |
| `get_optimal_next_path_steps()` | "What should I learn next, considering prerequisites?" |
| `get_learning_path_critical_path()` | "What's the fastest route to my life path?" |
| `get_knowledge_application_opportunities()` | "Where can I apply what I've learned?" |
| `get_unblocking_priority_order()` | "Which knowledge unlocks the most downstream items?" |
| `get_cross_domain_synergies()` | "What habits support my goals? What tasks reinforce my learning?" |
| `calculate_life_path_alignment()` | "How aligned am I with my life direction?" (5 dimensions, 0.0-1.0) |
| `get_schedule_aware_recommendations()` | "What's the right action RIGHT NOW given my energy and schedule?" |

The hub is built by `UserContextIntelligenceFactory` from the twelve domain services. The daily work plan is the flagship — it's the method that synthesizes everything.

**Doors.** No route calls a wrapper today: the Askesis API registers one route, `/api/askesis/ask`. The hub methods' first door is the Insights cards — `GET /insights/hub/{question}` answers methods 1, 4, 6, 7, 8 and 9 (the ninth, the dual-track perception rollup, has no wrapper); method 3 answers on the Ku reading page (`GET /explore/ku/{uid}/apply`); method 5 reaches `/api/context/next-action` through `UserService.get_daily_work_plan`. The wrappers are the staged second door: they become live when the conversation reaches a hub method by tool-selection, and until then are registered `PLANNED` in `scripts/detect_bloat.py` (`_ASKESIS_HUB_DOOR`). Method 2 waits on the LP walk (`_HUB_CRITICAL_PATH`). Full table: [USER_CONTEXT_INTELLIGENCE.md](../intelligence/USER_CONTEXT_INTELLIGENCE.md).

### Half 2: The Guided RAG Pipeline

This is the conversational Askesis — the `/api/askesis/ask` endpoint. A user types a question and gets a response shaped by their curriculum position and engagement history.

---

## The Pipeline: Step by Step

When a user asks Askesis a question, here's exactly what happens:

### Step 1: Load User Context

`UserService.get_rich_unified_context(user_uid)` runs the MEGA-QUERY against Neo4j and builds a `UserContext`: active entities, mastery levels, streaks, progress, enrolled paths, ZPD assessment, and temporal data.

### Step 2: LP Enrollment Gate

**No Learning Path = no Askesis.** If `user_context.enrolled_path_uids` is empty, the pipeline returns immediately with a message directing the user to enroll. This is intentional — Askesis is curriculum-anchored, not a general chatbot.

### Step 3: Classify Query Intent

`IntentClassifier.classify_intent(question)` uses **embeddings-based semantic similarity**. The user's question is embedded and compared against pre-computed exemplars for 6 intent types:

| Intent | Example Question |
|--------|-----------------|
| HIERARCHICAL | "What should I learn next?" |
| PREREQUISITE | "What do I need before async?" |
| PRACTICE | "How do I apply this?" |
| EXPLORATORY | "What's available to learn?" |
| RELATIONSHIP | "How are these topics connected?" |
| AGGREGATION | "How many tasks do I have?" |

This classification determines which context sections get included in the LLM prompt and which suggested actions get generated. It does NOT shape the RAG draw: `chunk_types` is hard-wired off at the call site (ruling 1 of the activation arc — intent shapes the answer, never what it may draw on).

> ⚠️ **ACTIVATED 2026-08-31 (PR-2).** Before that date the classifier had never returned any of
> these six in production: the gate was `IntelligenceThreshold.INTENT_CLASSIFICATION` = 0.65
> *average* cosine similarity across an intent's 8 exemplars, and on the ratified 45-query
> labelled set the best score spanned 0.112–0.540 — so every question classified as `SPECIFIC`
> and every intent-conditioned branch took its catch-all path. PR-2 kept the `mean` aggregation
> (measured best of the three candidate arms at the exact zero-wrong-activation frontier) and
> moved the gate to **0.35**: 19 of the 45 labelled queries now fire, none of them wrongly.
> Re-measure with `./dev eval-intent-classification` — the standing acceptance is
> `wrong_activations == 0` on the mean arm, not any particular fire count.
>
> One deliberate exclusion survives activation:
>
> - **The `_INTENT_CHUNK_TYPES` chunk filter stays off** — `retrieve_relevant_context`
>   hard-wires `chunk_types=None`. Switching the filter on is a separate, gated change
>   (`deferred-work.md` § "Per-Domain Chunking Knobs + Chunk-Type-Aware Retrieval", Named
>   work 4) and requires a thin-draw fallback in the same change.
>
> (`AGGREGATION` was briefly a second exclusion — PR-2 carved it out because nothing could
> answer a count question. The tool-selection first slice, same day, deleted the carve-out in
> the same commit that added the aggregation tool: a count question is now answered by an
> executed, user-scoped tool or explicitly declined — never generated.
> See `docs/roadmap/askesis-tool-selection-queries.md`.)
>
> `docs/roadmap/askesis-intent-classification-activation.md` is the contract; it carries the
> ratified baseline, the arm comparison, the history of the unreachable gate, and what would
> move the gate again.

**Error tolerance:** If the embeddings API is unavailable or exemplar loading fails, the classifier defaults to `SPECIFIC` intent rather than crashing the pipeline. ⚠️ **An INCOMPLETE exemplar load also answers `SPECIFIC`** (changed 2026-08-30). Individual exemplar failures are still skipped rather than raising, but the resulting set is not merely less precise — averaging over fewer exemplars *raises* the mean, so an intent left holding one exemplar scores its max, and the partial set is cached for the process's lifetime. A degraded load would therefore manufacture confident verdicts, and every downstream consumer would act on the least trustworthy classification the service can produce.

That fail-soft default is indistinguishable from a genuine low-confidence verdict at the call site, so anything that must tell an outage from a real classification calls `classify_intent_scored()` instead: it returns `Result[IntentClassification]` (intent + score + `confident`) and fails loudly rather than defaulting.

### Step 4: Extract Entities

`EntityExtractor.extract_entities_from_query(question, user_context)` uses fuzzy matching to find which specific entities (tasks, goals, habits, events, principles, choices, and the knowledge — Kus and PathSteps — the learner is engaged with) the user is referring to, reading every title from the rich context in memory rather than the graph. For example, "How's my REST API goal going?" matches a goal titled "Build REST API."

**Error tolerance:** If entity extraction fails (e.g., a domain service is unavailable), the pipeline continues with empty matches rather than crashing. The LLM can still answer the question using context from other pipeline stages.

### Step 5: Retrieve Relevant Context

`ContextRetriever.retrieve_relevant_context()` does two things:
- **Graph-based retrieval:** prerequisite chains, blocked knowledge, active tasks/goals — driven by the classified intent
- **Semantic search enrichment:** for learning-related queries, finds semantically similar knowledge units via embedding comparison

### Step 6: Load the PS Bundle

This is where the Socratic pipeline begins. `ContextRetriever.choose_path_step()` picks the step to guide on from the learner's **steps in progress** (their `IN_PROGRESS` steps not yet mastered): each is read as a PathStep first, then a step they are engaged with (`ENGAGED_WITH`, state `engaged`) comes before one they are not, and Askesis guides on the first that reads (ADR-059). A Learning Path's own step order is not read. A step whose stored properties do not read is passed over, so the choice can be a step the learner has started but not engaged with — Askesis leading them to what they have not committed to yet. `ContextRetriever.load_ps_bundle()` then loads the chosen step with everything connected to it:

```
PsBundle (frozen, loaded once per question)
├── PathStep            — the step itself (title, intent, mastery threshold, content)
├── LearningPath        — the parent path
├── KUs                 — atomic knowledge units trained by this step
├── Resources           — reference material (books, talks, films) cited by PathStep/KUs
├── Habits              — practice habits linked to this step
├── Tasks               — practice tasks linked to this step
├── Events              — (planned)
├── Principles          — (planned)
├── Edges               — semantic relationships between bundle entities
└── Learning Objectives — extracted from the PathStep
```

The bundle is the **scope window**. Every pedagogical decision operates within it. If the question falls outside the bundle, Askesis redirects gently.

**Resource integration (March 2026):** After the PathStep and KUs are fetched, ContextRetriever traverses `(PathStep/Ku)-[:CITES_RESOURCE]->(Resource)` to load cited reference material. Resources appear in `curriculum_context_text` as compact summaries and are referenced in guided prompts (SCAFFOLD, REDIRECT_TO_CURRICULUM, ENCOURAGING modes). This gives Askesis access to the full intellectual context — not just the teaching narrative, but the sources it draws from. Resources are also included in semantic search (embedding similarity).

**Partial failure tolerance:** All 7 entity services (path steps, KUs, habits, tasks, events, principles, LP) are required at construction — missing services cause a clear construction-time error rather than silent empty bundles at query time. At runtime, the bundle fetches entities in parallel via `asyncio.gather(return_exceptions=True)`. If any individual fetch fails (e.g., a network timeout), that collection defaults to empty — the bundle is built from whatever succeeds. Resource fetching also degrades gracefully — a failed read yields an empty resource list, and a Resource whose stored properties hold a value its field cannot read fails that read, so the bundle cites nothing. A minimal bundle (just the PathStep) still enables GuidanceMode decisions like OUT_OF_SCOPE and REDIRECT_TO_CURRICULUM.

**Token truncation:** `curriculum_context_text` (the cited resources, as references; a step's lesson body is held as its content chunks and reaches a prompt through chunk retrieval, not through the bundle) is truncated to `AskesisTokenBudget.MAX_CURRICULUM_CHARS` (~2500 tokens) to prevent exceeding LLM context windows when bundles are large.

If no bundle is available (no active PS, or the PS's stored properties do not read as a PathStep), Askesis falls back to context-aware LLM generation without the Socratic layer.

### Step 7: Determine GuidanceMode

This is the pedagogical heart. **Three sub-steps:**

**7a.** `EntityExtractor.extract_from_bundle(question, ps_bundle)` finds which KU UIDs from the bundle match the question (fuzzy matching against titles and aliases).

**7b.** `ZPDService.assess_ku_readiness(user_uid, target_ku_uids)` checks engagement evidence for those KUs. Evidence = has the user applied this KU via a task? Reinforced it via a habit? Reflected on it in a journal? Submitted work about it?

**7c.** `IntentClassifier.determine_guidance_mode()` runs a **deterministic decision tree** (no LLM, ~1ms) using the ZPD evidence:

| Evidence Strength | GuidanceMode | What Askesis Does |
|-------------------|-------------|-------------------|
| 2+ engagement signals | **SOCRATIC** | Asks the user to explain what they know. Does NOT give answers. |
| 1 signal, missing practice | **ENCOURAGING** | Acknowledges understanding, encourages practice activities. |
| 0 signals, KU in bundle | **EXPLORATORY** | Scaffolds via questions and analogies. Leads toward discovery. |
| No evidence / out of scope | **DIRECT** | Redirects to curriculum reading or acknowledges the question is outside scope. |

The decision tree always tutors to the **weakest** KU's evidence level. If the user asks about 3 KUs and has strong evidence for 2 but none for 1, the mode will be EXPLORATORY — scaffold the gap.

**User override:** The learner can select a preferred mode (Direct / Socratic / Exploratory) from the chat surface gear icon. When selected, it is sent as `preferred_mode` to `answer_user_question()` and applied via `dataclasses.replace(guidance, mode=preferred_mode)` after the ZPD decision tree runs. The override replaces the mode register but preserves pedagogical intent and zone evidence used to build the system prompt.

### Step 8: Build System Prompt

`ResponseGenerator.build_guided_system_prompt(guidance, ps_bundle, user_context, canon_context=None)` composes stance + grounding + pedagogy leaf + canon block (ADR-082 D1/D2): the authored `askesis_stance` fragment heads the prompt, the `render_askesis_grounding` projection supplies the learner block (skeleton contexts render nothing and the block is skipped), a mode-specific builder supplies the leaf, then the PS-scoped canon readings block is appended when passages were drawn (ADR-077 — mode-aware: DIRECT gets answer-grounding framing, the other modes keep the Socratic method paragraph). The facet/context-aware branch heads with the same stance (`LLMService._build_context_aware_system_prompt`, ADR-082 D3) and carries the same grounding projection via `build_llm_context` (ADR-082 D2). Each mode has its own builder:

- **DIRECT:** Three sub-cases: redirect to unread curriculum (`askesis_guided_redirect`), out-of-scope warm redirect (`askesis_guided_out_of_scope`), or user-overridden in-scope direct answer (`askesis_guided_direct`).
- **SOCRATIC:** "Ask the learner to explain. Do NOT give answers. Test understanding."
- **EXPLORATORY:** "Guide through questions and analogies. Do NOT explain directly."
- **ENCOURAGING:** "Acknowledge understanding. Connect to practice activities."

The curriculum content from the bundle is injected as hidden context — the LLM can reference it to guide the conversation, but it's marked as "do NOT share directly" (the `askesis_curriculum_reference` template frames the user turn: the curriculum, then the learner's message).

### Step 9: Generate Answer

The LLM receives:
- **System prompt:** mode-specific pedagogical instructions
- **User message:** the question, prefixed with hidden curriculum context (if bundle exists)
- **Parameters:** temperature 0.7, max 500 tokens

Without a bundle, Askesis uses `generate_context_aware_answer()` with the full UserContext summary instead.

**Pipeline timeout:** The entire pipeline (Steps 1–10) runs under `asyncio.wait_for()` with a 30-second timeout (`AskesisPipelineTimeout.ANSWER_QUESTION_SECONDS`). If the pipeline exceeds this — due to a slow Neo4j query, unresponsive LLM, or network issue — it returns `Result.fail()` with a user-friendly message rather than hanging indefinitely. Both `answer_user_question()` and `process_query_with_context()` have independent timeouts.

### Step 9b: Format Citations

After LLM generation, `QueryProcessor._retrieve_citations_for_knowledge_units()` calls `AskesisCitationService.format_citations_for_askesis()` for each matched knowledge UID (up to 3). The citation service follows the entity's outgoing `REQUIRES_KNOWLEDGE` chain (`(entity)-[:REQUIRES_KNOWLEDGE*1..3]->(prerequisite)`, the direction every writer records — see GRAPH_CONTRACT) via `ProvenanceQueries.build_citation_export_query()`, keeping only edges that carry `evidence`, and returns `RelationshipCitation` objects. A matched entity with no evidenced prerequisite yields no text; `has_citations` is true only when a Sources & Evidence section was actually appended to the answer.

The citation service is wired at bootstrap: `AskesisCitationService(backend=ps_service.core.backend)` → passed through `create_askesis_service()` → `AskesisDeps.citation_service` → `QueryProcessor`. Without the service (if `citation_service` is `None`), citation formatting returns an empty string — the answer is still generated, just without source references.

### Step 10: Assemble Response

The final response includes:
- **answer:** the LLM-generated text (with citations appended when available)
- **context_used:** which entities and data informed the answer
- **suggested_actions:** next steps (at-risk habits, overdue tasks, learning path continuation)
- **confidence:** calculated from context availability, citations, and entity matches
- **guidance_mode:** which pedagogical mode was used (if guided)
- **citations:** prerequisite chain source references from `AskesisCitationService`

---

## State Analysis & Recommendations

Beyond the conversational pipeline, Askesis provides state analysis through two sub-services and a shared pure-function module.

### The Circular Dependency Problem (and How state_scoring.py Solves It)

UserStateAnalyzer needs recommendation data to produce a complete analysis. ActionRecommendationEngine needs state scores to prioritize actions. This is a textbook circular dependency — each service needs the other's output.

The solution: extract the shared math into **pure functions** in `state_scoring.py`. Both services import these functions; neither imports the other.

| Function | Input | Output | What It Computes |
|----------|-------|--------|-----------------|
| `score_current_state()` | UserContext | float (0.0-1.0) | Baseline quality from 5 binary factors: not blocked (+0.1), workload <70% (+0.1), no at-risk habits (+0.2), overdue items (-0.2), >5 blocked tasks (-0.1) |
| `find_key_blocker()` | UserContext | str \| None | The unmastered prerequisite blocking the most Kus (counts across `unmet_prerequisites_by_ku()`: each Ku of the `ku_prerequisites` map the user has not mastered, with its prerequisites outside `mastered_knowledge_uids`) |
| `calculate_momentum()` | UserContext | float (0.0-1.0) | 3-factor weighted average: task completion rate (10/10 = 1.0), habit streak average (14-day benchmark = 1.0), learning velocity |
| `calculate_domain_balance()` | UserContext | float (0.0-1.0) | Inverse of standard deviation across domain progress — lower variance = better balance |

These functions have **zero side effects** and **zero service dependencies**. They take a UserContext, return a number. This pattern could be applied anywhere two services share scoring logic.

### UserStateAnalyzer

Reads UserContext and produces an `AskesisAnalysis` — a frozen dataclass containing:

**Context summary** — per-domain structured dict exposed in the API response, read directly from UserContext for API consumers (the LLM prompt text reads UserContext through the `ASKESIS_GROUNDING_FIELDS` projection instead — ADR-082 D2):

| Section | Fields |
|---------|--------|
| `tasks` | active, overdue, blocked, due_today |
| `goals` | active, average_progress, nearing_deadline |
| `habits` | active, at_risk, longest_streak, average_streak |
| `events` | upcoming, today |
| `knowledge` | mastery_average, mastered, in_progress, ready_to_learn, learning_velocity, current_learning_path |
| `capacity` | workload, is_blocked, is_overwhelmed, has_overdue |
| `life_path` | alignment_score, is_aligned (only when life_path_uid set) |

UserContext is the shared data source; `_summarize_context` picks its fields freely for the structured API response, while the prompt-facing render is constrained to the explicit `ASKESIS_GROUNDING_FIELDS` list (ADR-082 D2 scope-creep mitigation).

**Health metrics** (each 0.0-1.0, combined into weighted `overall`):
- `consistency` — habit streak average / 30-day benchmark (weight: 30%)
- `progress` — goal advancement percentage (20%)
- `balance` — domain distribution via `calculate_domain_balance()` (15%)
- `momentum` — learning velocity via `calculate_momentum()` (15%)
- `sustainability` — 1.0 minus workload score (20%)

**Risk assessment:** habit risk (streaks at danger), goal risk (stalled goals), overload risk (the workload score: what is left of today over the day's capacity), stagnation risk (no recent progress).

**Pattern detection:** habit-goal correlation, learning velocity acceleration/deceleration, high workload warnings.

**Insights** — typed `AskesisInsight` objects at three severity levels:
- **RISK:** at-risk habits, blocked progress, high workload
- **OPPORTUNITY:** multiple ready-to-learn KUs, high-momentum domains
- **PATTERN:** habit-goal correlations, learning velocity trends

The analyzer does NOT generate recommendations — it receives them. The `AskesisService` facade orchestrates: get insights first, pass them to the recommendation engine, then pass recommendations back into the final analysis assembly.

### ActionRecommendationEngine

Three responsibilities:

**1. Next best action** (`get_next_best_action()`) — a strict priority cascade:

| Priority | Trigger | Action |
|----------|---------|--------|
| **CRITICAL** | Habit with 14+ day streak at risk of breaking | "Complete [habit] to protect your streak" |
| **HIGH** | Key blocker identified by `find_key_blocker()` | "Unblock [prerequisite] — it's holding back N items" |
| **MEDIUM** | Goal between 50-100% completion | "Advance [goal] — you're X% there" |
| **LOW** | No urgent actions | "Establish a daily learning habit" |

Each level checks and falls through to the next if no match. The cascade always produces an action.

**2. Workflow optimizations** (`optimize_workflow()`) — structural suggestions: consolidate habits (when >10 active), align goals with life path, optimize knowledge paths, suggest MOC creation.

**3. Future state prediction** (`predict_future_state(days_ahead=7)`) — projects at-risk habits, goal completion likelihood, and knowledge readiness based on current trajectory.

### Orchestration Flow

The `AskesisService` facade eliminates the circular dependency at the orchestration level:

```
AskesisService.analyze_user_state(user_context)
  1. state_analyzer.identify_patterns()     → insights (or [] on failure)
  2. recommendation_engine.generate_recommendations(insights)  → recommendations (or [])
  3. recommendation_engine.optimize_workflow()  → optimizations (or [])
  4. zpd_service.assess_zone()              → zpd_assessment (or None)
  5. state_analyzer.analyze_user_state(     → AskesisAnalysis
       recommendations=recommendations,
       optimizations=optimizations,
       zpd_assessment=zpd_assessment,
     )
```

Each step uses whatever the previous steps produced. If any step fails, its output defaults to empty — the final analysis is assembled from whatever succeeded.

---

## Error Boundaries

Askesis requires `INTELLIGENCE_TIER=full` — it depends on Neo4j, an LLM, and an embeddings service. All three can fail. Here's what happens when they do.

### Construction vs. Runtime Failures

Askesis draws a hard line between **missing dependencies** (construction) and **failing operations** (runtime):

- **Construction (fail-fast):** All 7 entity services, the intelligence factory, LLM service, and embeddings service are required at `__init__`. A missing dependency raises immediately — no silent `None` defaults, no empty stubs. You find out at startup, not at query time.
- **Runtime (partial tolerance):** Once constructed, individual operations can fail without killing the pipeline. The pattern: `asyncio.gather(return_exceptions=True)` + default to empty on failure.

### Pipeline Timeout

The entire RAG pipeline (Steps 1–10) runs under `asyncio.wait_for()` with a **30-second timeout** (`AskesisPipelineTimeout.ANSWER_QUESTION_SECONDS`). This catches:
- Slow Neo4j MEGA-QUERY (cold cache, large graph)
- Unresponsive LLM API (rate limit, network partition)
- Cascading slowness from multiple partial failures

The budget is sized for the **first question of a process**, which pays the one-time costs inside it: the rich UserContext build on a cache miss (MEGA-QUERY + ZPD capstone, ~10s on a cold graph) and the intent-exemplar embedding load (48 texts, embedded `EmbeddingFanOut.MAX_IN_FLIGHT` abreast — a couple of round-trips, not 48). A warm question completes in ~3–5s.

On timeout: `Result.fail()` with user message *"Your question is taking too long. Please try again."* Both `answer_user_question()` and `process_query_with_context()` have independent timeouts — a slow query processor doesn't block the outer pipeline indefinitely.

### What Fails and What Happens

| Component | Failure Mode | Pipeline Response |
|-----------|-------------|-------------------|
| **UserContext load** | Neo4j down or MEGA-QUERY fails | Pipeline cannot proceed — returns `Result.fail()` |
| **Intent classification** | Embeddings API unavailable | Answers `SPECIFIC` — the catch-all verdict, never a chunk-type filter (pinned by `test_askesis_intent_filter_activation_guard.py`) |
| **Intent classification** | Individual exemplar embedding fails | Skipped, but the LOAD is then incomplete → every classification answers `SPECIFIC` (a smaller denominator raises the mean, so a degraded set scores *higher*) |
| **Entity extraction** | Domain service unavailable | Continues with empty matches — LLM still answers using other context |
| **PS bundle fetch** | One of 7 entity fetches times out | That collection defaults to empty; bundle built from what succeeds |
| **PS bundle fetch** | All fetches fail | Minimal bundle (just the PathStep) — still enables GuidanceMode |
| **PS bundle fetch** | No step in progress | Falls back to context-aware generation without Socratic layer |
| **Step choice** | A step in progress holds a value its field cannot read (or no uid) | Logged at ERROR naming the step and the refused value; the step is no candidate, so Askesis guides on the next step in progress that reads. The answer closes by naming each step passed over ahead of the choice and the step it works from instead |
| **Step choice** | No step in progress reads | Each refusal logged at ERROR; context-aware generation without Socratic layer, the answer closing with the steps it could not open |
| **PS bundle build** | A cited Resource holds a value its field cannot read | The cited-resources read fails, logged at ERROR; the bundle carries no citations and guidance is still answered |
| **ZPD assessment** | ZPD service fails | Continues with empty evidence — GuidanceMode still determined (less informed) |
| **Citation formatting** | Citation service `None` or graph query fails | Citations omitted — answer still returned without source references |
| **LLM generation** | LLM API error or timeout | `Result.fail()` — no fallback (this is the terminal step) |
| **Token overflow** | Bundle has too many Articles | `truncate_to_budget()` truncates to `MAX_CURRICULUM_CHARS` (~2500 tokens) |

### The Degradation Ladder

The pipeline degrades in stages, not all-or-nothing:

1. **Full pipeline** — all services respond, bundle complete, ZPD evidence available → Socratic guidance with rich context
2. **Partial bundle** — some entity fetches failed → guided response with narrower scope
3. **No ZPD evidence** — ZPD service failed → GuidanceMode defaults to EXPLORATORY (scaffold)
4. **No entity matches** — extraction failed → LLM answers from UserContext summary alone
5. **No bundle** — no step in progress, or none that reads → context-aware answer without Socratic layer (a step that does not read is named in the answer)
6. **No enrollment** — user has no Learning Path → immediate redirect (no computation wasted)
7. **Pipeline timeout** — 30s exceeded → clean failure with retry message

Stages 1–5 return a response (degraded but functional). Stages 6–7 return a failure.

### Error Handling Patterns Used

**`@with_error_handling` decorator** — wraps async methods with try/except, categorizes exceptions into 6 error types (validation, database, integration, business, not_found, system), and returns `Result.fail()` with rich `ErrorContext`. Used on all public methods in UserStateAnalyzer and ActionRecommendationEngine.

**`asyncio.gather(return_exceptions=True)`** — used in PS bundle loading. Each entity fetch runs in parallel; if one raises, the others continue. Failed fetches are logged and defaulted to empty.

**Result cascade** — the facade orchestration (state analysis) checks `result.is_error` at each step and substitutes empty defaults rather than propagating failures upward. The final assembly always runs.

---

## What Makes Askesis Work

Three things distinguish Askesis from a generic AI assistant:

1. **Curriculum anchoring.** Every conversation is scoped to the user's Learning Path and current Path Step. The LLM has access to the actual teaching content (PathStep body + KUs), not just metadata.

2. **ZPD-driven pedagogy.** The mode of response is determined by measured engagement evidence, not heuristics or LLM judgment. A deterministic decision tree ensures consistent pedagogical behavior.

3. **Cross-domain synthesis.** The daily work plan, learning recommendations, and life path alignment score all draw from the complete UserContext — all entity types, not just one domain.

---

## What's Not Yet Built

| Feature | Status | Why It Matters |
|---------|--------|---------------|
| Journal signal extraction | Phase 2 — `JournalInsight` shape defined | Journals reveal what the user actually understands vs. what they've merely encountered |
| Neo4j conversation persistence | Deferred | Cross-session continuity ("last week we discussed X") |
| Teacher interface | Deferred | Teachers shaping what Askesis says to their students |
| Prompt template migration | **Partial** — guided system prompts (8 templates) + the `askesis_stance` head on both branches migrated (ADR-082 D1, founder-overridable via `data/instructions/`); LLM context assembly + the rest of the Q&A/planning prompt remain programmatic | Editable pedagogical prompts without touching Python |
| Events + Principles in PS bundle | Planned | Currently empty tuples — will populate from graph_context |
| Resource access expansion | Planned | Broader resource discovery beyond CITES_RESOURCE — semantic search across all Resources |
| Fine-tuned model | Deferred | Training on conversation data once volume exists |

---

## Key Files

| Purpose | File |
|---------|------|
| Facade | `core/services/askesis_service.py` |
| Factory | `core/services/askesis_factory.py` |
| RAG orchestration | `core/services/askesis/query_processor.py` |
| Intent classification | `core/services/askesis/intent_classifier.py` |
| System prompt generation | `core/services/askesis/response_generator.py` |
| Entity extraction | `core/services/askesis/entity_extractor.py` |
| Context + PS bundle loading | `core/services/askesis/context_retriever.py` |
| State analysis | `core/services/askesis/user_state_analyzer.py` |
| Recommendations | `core/services/askesis/action_recommendation_engine.py` |
| Pure scoring functions | `core/services/askesis/state_scoring.py` |
| Citation formatting | `core/services/askesis_citation_service.py` |
| Citation Cypher queries | `adapters/persistence/neo4j/query/_provenance_queries.py` |
| Types/dataclasses | `core/services/askesis/types.py` |
| PS Bundle model | `core/models/askesis/ps_bundle.py` |
| GuidanceMode enum | `core/models/enums/metadata_enums.py` |
| PedagogicalIntent enum | `core/models/askesis/pedagogical_intent.py` |
| Token truncation | `core/utils/text_truncation.py` |
| Token budget constants | `core/constants.py` (`AskesisTokenBudget`) |
| Protocols (17 methods) | `core/ports/askesis_protocols.py` |
| API routes (20 endpoints) | `adapters/inbound/askesis_api.py` |
| UI routes | `adapters/inbound/askesis_ui.py` |
| Stance template (heads both branches, ADR-082) | `core/prompts/templates/askesis_stance.md` |
| Guided prompt templates (8) | `core/prompts/templates/askesis_guided_*.md` |
| Interaction pattern templates (4, staged — PLANNED, ADR-082 D4) | `core/prompts/templates/askesis_scaffold_entry.md`, `askesis_socratic_turn.md`, `askesis_ku_bridge.md`, `askesis_journal_reflection.md` |
