---
title: "Activity Links Arc — Registered Residuals"
updated: 2026-12-28
status: "registered"
registered: "2026-10-04 to 2026-10-08 (the censuses of Activity Links arc PRs 1c–5)"
trigger: "the next touch of the subsystem an item names (each item carries its file and line), or the quarterly review walk"
check: "re-read each item at its cited line; an item whose code no longer matches its description moves to done/ or is struck"
---

# Activity Links Arc — Registered Residuals

*Case file for the [deferred-work.md](deferred-work.md) entry of the same name; move to `done/` when nothing in it remains open.*

The defects the [Activity Links arc](done/activity-links-arc.md) found outside its own scope and
registered rather than fixed (arc doc § Defects found by the census, the bullets ending "outside
the arc; registered by PR N's census"). Every one was re-verified live on `main` `322d133fd` at
the arc's close (2026-10-08): all 27 still hold. Each item keeps the census's number; the file and
line are where the defect is, not where the fix goes. Items whose nearest home is another live
case file say so.

Two kinds recur. **A reader of a key nothing writes** (items 10, 12, 13, 14, 16, 27; 6 is struck): a
bucket, context field or projection name that no statement emits, so the reader is dead and its
feature silently returns nothing — the shape the arc fixed for the goal page, `/self-checkin` and
`EventCrossContext`. **A door that drops what it was given** (items 5, 7, 18, 25): a request field
or DSL link parsed and discarded, answering 200 and writing no edge.

## 1. Link doors and the DSL

5. `GoalUpdateRequest` accepts `required_knowledge_uids`, `supporting_habit_uids` and
   `supporting_principle_uids`, and `to_intent()` carries none of them: an update that sends one
   answers 200 and changes no edge — `core/models/goal/goal_request.py:182` (`to_intent()`
   at 222–252). Registered by PR 2.
7. `@context(principle) @link(goal:…)` is parsed and discarded: the DSL's principle converter
   builds a `PrincipleCreateRequest`, which has no link field —
   `core/services/dsl/activity_domain_converters.py:351`. Registered by PR 2.
18. `@context(choice) @link(principle:…)` is parsed and dropped, and choice create has no
   principle field (no `informing_principle_uids`), so the choice side has two fewer doors than
   the goal side — `core/services/dsl/activity_domain_converters.py:413`. Founder, 2026-10-05:
   left unwired. Registered by PR 3. Which arc wires it is the question in
   [follow-ons § 2](activity-links-follow-ons.md).
25. The DSL's task converter (`activity_to_task_request`) drops `@link(principle:…)`, while the
   habit and goal converters keep theirs — `core/services/dsl/activity_domain_converters.py:137`.
   Registered by PR 5.
15. `GET /api/choices/aligned-with-principle` (`ChoicesService.find_choices_aligned_with_principle`)
   reads a semantic-relationship filter, not the principle ↔ choice link, so a choice a principle
   informs is not returned unless a semantic edge also says so —
   `core/services/choices_service.py:499`. Registered by PR 3.

## 2. Readers of keys nothing projects or writes

6. ~~`get_principle_conflict_analysis` read the bucket `"goals"`, a key no context emits.~~
   Struck: it reads each principle's `supported_goals` (direct links
   only), pinned by `tests/integration/routes/test_activity_intelligence_readers.py`.
10. `GoalsProgressService._get_relationships_from_rich_context` reads a goal's rich-context keys
   `supporting_habits`, `aligned_paths` and `guiding_principles`, none of which the user context's
   goals statement emits (it projects `sub_goals` and `required_knowledge`),
   so the relationships it builds hold no habit, path or principle; its caller
   (`calculate_goal_progress_with_context`) is reached only through a facade delegator nothing
   calls — `core/services/goals/goals_progress_service.py:573`,
   `adapters/persistence/neo4j/user_context_queries.py:369-372`. Registered by PR 2. (Its
   `PrinciplesPlanningService` half — `aligned_principles` read off the same goal context — is
   struck by F8-2c, which reads `principles_by_goal`.)
12. ~~`UserContext.decisions_against_principles` has no writer, so the sidebar's Principles dot
   and life-path intelligence read it as 0.~~ Struck by row 6b of
   [the UserContext fields arc](done/usercontext-fields.md) (#1920): the rich build writes it as the
   count of the user's choices marked as going against a principle they own
   (`(Choice)-[:CONFLICTS_WITH_PRINCIPLE]->(Principle)`, the mark made on the choice's page),
   pinned by `tests/integration/routes/test_choice_against_principle_doors.py`.
   `decisions_aligned_with_principles` is written by the rich build since row 6 of that arc (the
   user's choices a principle they own informs) — `core/services/user/unified_user_context.py`;
   readers `ui/activities/domain_stats_config.py` (`principles_status_args`) and
   `core/services/user/intelligence/life_path_intelligence.py`. Registered by PR 3.
13. `ContextualChoice.aligned_principles` is never passed when the daily plan builds its choices,
   so the core-principle relevance boost never fires in the plan's choice step —
   `core/services/choices_service.py:313`. Registered by PR 3.
14. `ContextualPrinciple.guided_choices` is never written — `core/models/context_types.py:995`.
   Registered by PR 3.
16. The principle's dual-track assessment describes "recent choices" it does not read (the code
   reads `supported_goals` and `inspired_habits`), and the adherence trends read the nonexistent
   buckets `choices` and `habits` — `core/services/principles/_alignment_intelligence_mixin.py:204`
   and ~385. Registered by PR 3.
26. ~~`PrinciplesPlanningService` read a task's and an event's `guiding_principles`, a key no
   statement projects.~~ Struck by F8-2c: the planning service reads the rich build's
   `principles_by_task` / `principles_by_goal` (the `principle_support` statement), and the event
   leg is deleted — nothing writes `DEMONSTRATES_PRINCIPLE` (ruling Q11, 2026-10-09).
27. `assess_principle_alignment` hard-codes no recent tasks and a task count of 0 ("Principles
   don't directly relate to tasks") and ignores the `aligned_tasks` bucket `PRINCIPLES_CONFIG`
   emits — `core/services/principles/_alignment_intelligence_mixin.py:98`. Registered by PR 5.
2. `PRINCIPLE_REFLECTION_CONFIG` declares the method key `"trigger"` four times, and
   `get_relationship_by_method` returns the first, so a keyed read of it would see only goals. No
   service is built from that config — latent — `core/models/relationship_registry.py:1565,1572,1579,1586`
   (lookup at 415). Registered by PR 1c.
11. ~~`principle_integration_score` can exceed 1.0: `user_context_populator.py` divides the choices
   any principle informs (read through the principles statement, unwindowed) by the choices in the
   user-context window, and life-path alignment weights the score 30%. PR 3 raised the numerator
   for everyone, since a link made at the choice's door now counts —
   `core/services/user/user_context_populator.py:820`. Registered by PR 3.~~
   Struck: the score is the principle-choice-outcomes statement's informed choices over every owned
   choice, both all time and uncapped (`PRINCIPLE_CHOICE_OUTCOMES_QUERY`,
   `tests/integration/test_principle_choice_outcomes.py`).

## 3. Readers of edges nothing writes

17. ~~`cross_domain_backend.py`'s `_CHOICE_CONFLICT_COUNT_QUERY` counts
   `(choice)-[:CONFLICTS_WITH_PRINCIPLE]->(principle)`, an edge no choice writes (the registry
   defines the type principle → principle only), so the conflict count is always 0.~~ Struck by
   row 6b of [the UserContext fields arc](done/usercontext-fields.md) (#1920): the choice's page writes
   the edge and the registry declares it at both ends. The statement is unchanged, and it counts
   a different set from `decisions_against_principles`: choices created in its window that hold
   the edge to any principle, the user's own or not (that ledger's § Row 6b, measured) —
   `adapters/persistence/neo4j/cross_domain_backend.py`. Registered by PR 3.

## 4. Goal progress and cancel

19. The goal-cancel guard sits on one door only: `GoalsService.cancel_goal`, reached through
   `POST /api/goals/{uid}/status`. `GoalUpdateRequest` carries `status`, so
   `POST /api/goals/update` and the goal edit form (`POST /goals/edit`) reach
   `GoalsCoreService.update_goal` with CANCELLED and skip it (`update_goal` runs only
   `status_transition_guard`) — `core/services/goals/goals_core_service.py:864`. Registered by PR 4.
21. Changing a goal's `measurement_type` recomputes nothing: a goal turned TASK_BASED keeps its
   stored figure until its next contribution change or `./dev reconcile-goal-tallies` (the update
   publishes only `GoalUpdated`) — `core/services/goals/goals_core_service.py:886`. Registered by
   PR 4.
22. `GoalProgressUpdated` documents `old_progress` / `new_progress` as 0.0–1.0, but the recomputes
   publish percentages (0–100), and `GoalEventHandlerService.handle_goal_progress_updated` reads
   them on the 0–1 scale: its stall check's `< 0.01` delta and `:.0%` formatting are a hundredfold
   off — `core/services/goals/goal_event_handler_service.py:299`; publishers
   `core/services/goals/goals_progress_service.py:1098,1466`; `core/events/goal_events.py:138`.
   Registered by PR 4.
20. The vault deletion sweep (`VaultReconciler`) classifies each retired task as open from the
   status its listing read, then writes CANCELLED through `update_task`, whose guard refuses no
   prior (a prior of COMPLETED is accepted); a task completed between the read and the write is
   cancelled from COMPLETED — `core/services/vault/vault_reconciler.py:1200`;
   the guard it reaches, `core/services/completion_stamp.py:428` (`status_transition_guard`), has no
   terminal-prior refusal. Registered by PR 4.

## 5. Ingestion

8. Two vault files can author one edge: a principle file's `connections.supports_goal` and a goal
   file's `connections.supporting_principles` (as a habit file's `connections.supports_goal` and a
   goal file's `connections.supporting_habits` already could). Each file's tracker row fingerprints
   the edge under its own key, so dropping the line from one file retracts the edge while the other
   file still declares it; the unchanged file is skipped on the next sync and does not write it
   back until it is edited or forced — the retract has no check for another declaring file —
   `adapters/persistence/neo4j/ingestion_write_backend.py:328` (caller
   `core/services/ingestion/batch.py:1562`). Registered by PR 2.
9. An unregistered `connections.*` frontmatter key is not refused: the preparer flattens every
   `connections` entry and only a registered field is turned into edges and kept off the node, so
   a retired or misspelt key writes no edge and gives no warning —
   `core/services/ingestion/preparer.py:380`. Registered by PR 2.

## 6. Task update fields and the dependency edges

23. `TaskUpdateIntent.prerequisite_knowledge_uids` and `prerequisite_task_uids` are stored as node
   properties on update (the update's edge split resets only habit, knowledge, goal and principle;
   the mapper's skip set does not list them), while task create writes them as
   `REQUIRES_KNOWLEDGE` and `BLOCKED_BY` edges — the shape PR 5 fixed for `aligned_principle_uids`
   — `core/services/tasks_service.py:481-486`; `adapters/persistence/neo4j/neo4j_mapper.py:50`.
   Registered by PR 5.
24. `TaskRelationships.prerequisite_task_uids` reads the key `prerequisite_tasks`, which is
   `DEPENDS_ON`, while the create field of the same name writes `BLOCKED_BY`, so a prerequisite
   set at create never reaches that reader — `core/services/tasks/task_relationships.py:25`;
   registry `:588`; `core/services/tasks/tasks_core_service.py:592`. Registered by PR 5. Its home is
   the same-type pass, [follow-ons § 3](activity-links-follow-ons.md).
1. ~~The task and event "replace" paths (`TasksService._delete_edges_of_kind`,
   `EventsService._replace_edge`) find the edges to delete through `get_related_uids`, which the
   far-node wall scopes: an `APPLIES_KNOWLEDGE` edge to a Ku since reverted to draft is withheld,
   so it is not deleted when the set is replaced, and comes back beside the new set on republish.~~
   Struck: both paths now replace through
   `UnifiedRelationshipService.replace_relationships`, whose statement deletes every edge of the
   key's type and kind — no wall-scoped read decides what goes. Registered by PR 1c.

## 7. Search enrichment

3. Search enrichment (`_search_raw_mixin.py`'s graph-enrichment matches, one `OPTIONAL MATCH` per
   pattern) composes no wall: a hit's `graph_context` lists the node at the far end of each
   edge whoever owns it and whether or not it is published, and carries no edge-property filter,
   so a goal's `essential_habits` / `critical_habits` / `optional_habits` would each list every
   supporting habit — `adapters/persistence/neo4j/_search_raw_mixin.py:514-534`. Registered by
   PR 2. Measured 2026-11-30, with each domain's registry patterns set in-process:
   - Ownership: on a seeded graph, an anonymous PathStep search listed another user's private
     task (`applied_in_tasks`) and goal (`required_by_goals`, `dependents`) by title.
   - Publication: the same search listed a draft Ku and a draft step; on the live graph the Ku
     rows listed 9 draft steps, PathStep 4, LearningPath 2. `build_far_node_clause` alone does not
     close this: under a shared anchor (a Ku, a step) it keeps every shared node, drafts included.
   - Cost: planning a never-seen enriched statement took ~7.0 s for PathStep (24 patterns) and
     ~3.5 s for Task (15), against a ~0.6 s round trip; the statement interpolates `LIMIT` and
     `SKIP` as literals (`:553-554`), so every new page depth, page size and filter combination is
     planned again, and the enrichment runs on every matched node before the page is cut. A
     page-first statement with one pattern comprehension per pattern listed the same neighbours
     and planned in ~1.1 s.
   - Display: the one renderer of a hit's `graph_context` is the search page's card
     (`ui/search/components.py`). For a revised exercise, which the page searches only when its
     Type names it, `_render_revision_card` reads one generated name, `revises_exercise` (the
     card's heading), and never `submissions`. For the page's seven types, none of which carries
     a pattern, `_render_graph_context` reads three names,
     `prerequisites`, `enables` and `supporting_goals`, each a sequence of the neighbours the
     search found (a `GraphNeighbour`, holding the neighbour's title), and three keys no search
     computes:
     `prerequisites_met`, `learning_state` and `view_count`. Unless `prerequisites_met` is `True`
     or `False`, its prerequisites badge states the count and makes no met / required claim. Of the three
     names only `prerequisites` is generated, by the PathStep registry's `REQUIRES_STEP`
     pattern; `enables` and `supporting_goals` by nothing. Exercise generates names no card
     reads, and so do RevisedExercise's `responds_to_feedback` and `submissions`
     ([SEARCH_ARCHITECTURE § UI Badges](../architecture/SEARCH_ARCHITECTURE.md#ui-badges)).

   **The wall is the first step of wiring any domain's enrichment**: an ownership wall and the
   publication clause on every neighbour, before a config carries a registry pattern.

   Two hand-written patterns are live without one. `ExerciseService`'s config lists every
   submission's title under `submissions`, whoever wrote it (the statement collects each uid
   too, and the read keeps only the title); `RevisedExerciseService`'s
   lists the entries that answer a revision. Those include any entry its owner holds against it
   (the turn-in door admits the addressee alone, but such an entry can stand in the graph), and
   a revision's search answers its
   addressee too (ADR-085 §2), so the student's faceted hit for a revision carries the title of
   the teacher's entry. The `/search` page receives that row when its Type is revised exercises
   and draws none of it: its card reads the row's `revises_exercise` title and the facts its own
   statement read (the hit's `row_facts`), never `submissions`
   (`tests/integration/test_search_page_revisions.py`); the unified door's revision row carries
   no neighbours (`tests/integration/test_revision_addressee_audience.py`). No caller names
   Exercise to the faceted search; `/search/results` names RevisedExercise when its Type does. It
   has five callers: `/api/explore/search` and `/explore/library/content` (the library's two
   types, item 28), `/search/results` (narrowed by `scope_to_search_page` to its page's seven
   types, or to revised exercises by Type),
   `intelligent_search` (the six Activity domains, by `domain`), and the offline script
   `scripts/eval_chunk_retrieval.py` (Ku and PathStep, no user). A search that names one domain
   answers that domain or its failure, so a failed Activity search reaches no other domain, and
   a signed-out search naming an Activity domain answers no rows; neither reaches the Exercise
   search. What reaches it is a faceted search naming exercises, or one naming no type with a
   filter or no query (the faceted sweep) — no door sends either, and a reader's own such
   search lists another user's submission there. No response carries the neighbour list: the
   library card reads no `graph_context`, and the one renderer that does is the search page's
   card. It is fetched, held server-side and dropped — one renderer change away from a disclosure.
   `tests/unit/services/test_graph_enrichment_census.py` holds that exactly these two configs
   carry patterns.
4. ~~`DomainConfig.graph_enrichment_patterns` is computed from the registry for every Activity
   and curriculum config, and nothing reads it: the faceted search reads the service's own
   `_graph_enrichment_patterns`. **Wire it or delete it.**~~ Answered 2026-11-30: neither wired
   nor deleted. The faceted search reads the config field (`BaseService.graph_enrichment_patterns`);
   the class attribute is gone; Exercise and RevisedExercise carry their patterns, unchanged, on
   their configs; the two factories set none, so every other domain's hits hold no
   neighbours, as before. `generate_graph_enrichment` stays, staged, behind item 3's wall.
   Registered by PR 3.
28. ~~`/api/explore/search` passes its `type` query parameter through `EntityType.from_string`
    without limiting it to the catalog's two types (Ku, PathStep), so a hand-typed
    `?type=exercise` or `?type=revised_exercise` runs that domain's faceted search: the path that
    reaches item 3's two live patterns (and renders exercises as library cards) —
    `adapters/inbound/explore_ui.py:113`, handler `explore_search` (`:172`).~~ Registered
    2026-11-30. Answered 2026-11-30: the door reads `type` against `LIBRARY_ENTITY_TYPES`
    (`_read_library_type`). Blank is both types; a word `from_string` resolves to Ku or PathStep
    is that type; any other word, or one naming no type, is a bare 400 and no search runs.
    Measured through the route before the fix, the same hole held for more words than the exercise
    pair: `lp` listed a learning path anonymously, and a signed-in caller's `task`, `goal` and
    `user_entry` listed their own rows, each as a "Path Step" card whose link found nothing; no
    word reached another user's row or a draft. The words the panel mints (blank, `ku`, `ps`) list
    what they listed. Held by `tests/integration/routes/test_library_search_words.py`.
