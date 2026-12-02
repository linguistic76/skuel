---
updated: 2026-12-02
---

# Route Map

Per-page description of user-facing routes, grouped by navigation section. Routes live in `/adapters/inbound/*_routes.py`; UI components in `/ui/`; static assets in `/static/`.

For layout primitives (`BasePage`, `SidebarPage`, `AuthPage`) and shared components, see [UI_COMPONENT_PATTERNS.md](../patterns/UI_COMPONENT_PATTERNS.md).

---

## Admin Navigation

An admin sees the one chrome every role sees (`ui/layouts/navbar.py`) — there is no admin navbar and no admin home. Admin (`/admin`) and Teaching (`/teaching/students`) are role-gated `MAIN_NAV_ITEMS` doors — centre links at lg+, `lg:hidden` rows on `/settings` below. `/` is a 303 to `/today` for every authenticated role. The admin pages share one sidebar (`ui/admin/layout.py`, `ADMIN_SIDEBAR_ITEMS`).

### `/admin/analytics` — Growth, Retention and Platform Usage

Admin-only read-only page (sidebar: "Analytics"), five cards. **Growth**: accounts in total, deactivated accounts as their own figure, and a table of the trailing twelve months, newest first: new accounts, the change from the month before as a count, the running total. A deactivated account stays counted in the month it signed up in; an erased one is counted nowhere. **Retention**: for each of the same months, how many users were present and how many of them were present the month after, as a count with the rate beside it ("2 of 3 (67%)"); the current month reads "month not over" and the month before it "so far"; and the mean days active per present user (the days each signed in or used the app), marked "≥" for a month before December 2026, when only the days with a sign-in were counted. A user is present in a month when they signed in during it or a live session of theirs was seen in it: the presence record, `(:User)-[:PRESENT_IN {sign_ins, days, last_day}]->(:Month {key})`, written by the sign-in and by a session's first request of a day (`SessionBackend`). Months and days are UTC, and the page says so. Then **User Distribution** (accounts by role), **Activity Totals (all time)** (every task, habit and goal, any status) and **Search Gaps**. Each card has its own error state: a read that failed shows "unavailable", never zeros. Route in `adapters/inbound/admin_dashboard_ui.py` → `AdminOrchestrator.get_analytics_data()` (an `AdminAnalyticsData`) → `AdminStatsService.get_growth()` / `get_retention()`, grouped counts on `CrossDomainBackend`; cards in `ui/admin/views.py`.

### `/admin/prereq-suggestions` — Prerequisite-Edge Suggestion Queue

Admin-only interactive queue (sidebar: "Prereq Edges"). "Generate suggestions" runs the on-demand pipeline (mid-band Ku-pair candidates → LLM judge on FULL tier; undirected pairs on CORE). Each row: pair titles + cosine + judge rationale, a relation/direction select that shows the ready Edge YAML file for that choice, **Copy file** (to the clipboard — the admin saves it in the content vault's `edges/`, and it lands in the graph on the next content sync) and **Reject** (client-side only). The page writes nothing (ADR-091 N3). Routes in `adapters/inbound/admin_dashboard_ui.py`; components in `ui/admin/prereq_views.py`.

### `/admin/knowledge-health` — Knowledge-Subgraph Structural Health

Admin-only read-only gauge (sidebar: "Knowledge Health"; ADR-080 Horizon-1). One consolidated corpus-level report over the knowledge subgraph (Ku / PathStep / LearningPath / Exercise — telemetry excluded): a headline **GDS-readiness score** with a progress bar, node counts, Ku degree distribution, and structural-coverage cards (composition, prerequisite-DAG depth/coverage, ORGANIZES/MOC, lateral density, practice coverage). Below: **authoring-guidance flags** (content gaps to fill) and the **orphan-Ku list** (isolated concepts, each linking to `/explore/ku/{uid}`). Serves curriculum authoring today and is the density signal for the deferred GDS work (Horizon 2). Route in `adapters/inbound/admin_dashboard_ui.py` → `AdminOrchestrator.get_knowledge_health()` → `AnalyticsService.analyze_knowledge_subgraph_health()`; page in `ui/admin/pages.py`. Also available as `./dev knowledge-health` (CLI) and as knowledge-scoped Prometheus gauges. CORE-safe (pure graph analytics, no AI).

---

## Regular User Navigation

One navigation, one rule (`ui/layouts/nav_config.py`): the chrome carries one door per SECTION, lit by a section key; a section's pages are its sidebar's rows. Section doors (`ICON_NAV_ITEMS` — the desktop centre links at sm+ AND the phone bottom-nav tabs below, the same four for every authenticated role, in order): **Tasks+** (`/today`, lit on every activity-sidebar page — Today, the calendar views, the six domains, the periodic notes, the GradeBook) → **Library** (`/explore/library`, lit on `explore` and `library`) → **PathSteps** (`/path-steps`) → **Submissions** (`/submissions`). An anonymous visitor gets Library + PathSteps. Role doors (`MAIN_NAV_ITEMS`): **Teaching** (`/teaching/students`) and **Admin** (`/admin`) — centre links at lg+, rows on `/settings` below. Right section (icon buttons): **Askesis** (`/askesis`) → **Insights** (`/insights`, lit on the Insights section — `/insights`, its stats and history, and the two analytics pages; the bar has no room for it from sm to md, where its row on `/settings` is the door) → **Shared** (`/profile/shared`) → notification bell → avatar (`/settings`, the account page — preferences, devices and, on phones, the sign-out row) → **Sign out** (`/logout`, sm+ only). The SKUEL brand link goes to `/explore` for authenticated users; `/` is a 303 to `/today`.

### `/groups` — Student-Facing Group-Shares Hub

Tabbed layout with one tab per group the student is a member of (capped at `MAX_STUDENT_GROUPS = 4`, enforced server-side in `GroupService.add_member()`). Each tab shows a single "Recent Shares" block HTMX-loaded from `GET /api/groups/{group_uid}/shared/preview` — peer-authored `UserEntry`s shared with the group (`(entry)-[:SHARED_WITH_GROUP]->(group)`; a turn-in sent to the teacher is `SUBMITTED_TO_GROUP` and never appears here, ADR-088 §2). The list is the Shared page's own reader narrowed to the group (`UnifiedSharingService.get_shared_with_me(via=group_uid)`), gated by the one audience fragment and excluding the viewer's own entries, so whatever is listed opens at `/gradebook/{entry_uid}` (the recipient card). Zero-group students see an `EmptyState`. UI in `ui/groups/hub.py` + `ui/groups/shared_preview.py`; routes in `adapters/inbound/groups_hub_routes.py`. Distinct from `/teaching/groups` (teacher-facing group management).

### `/explore` — Reading-First Explore Surface

Reading-column view (`max-w-[720px]` centered, `PageType.CUSTOM`, no sidebar) driven by `ExploreOrchestrator.get_reading_plan()`. Shell-first: shell loads immediately; `/explore/content` HTMX fragment delivers the plan. Alpine factory: `exploreReading` in `static/js/explore-reading.js`; the inline x-data seed carries minimal state (greeting, why-evidence, featured UID). All visual content is server-rendered in `ui/explore/reading_plan.py`.

**Sections (top to bottom) — real learner state only (de-faked 2026-07-04, care arc):**
1. **Greeting header** — time-of-day greeting (Alpine for greeting text); the "you finished X yesterday" line renders only from real read-history and collapses without it (no fabricated line until read-history intelligence exists).
2. **Hero article** — the next unread KU inside the user's active IN_PROGRESS PathStep (real "why"); falls back to the library's first published KU (`KuService.list_library`) with an honest label. Read button + save toggle (Alpine optimistic).
3. **Path step** — the user's real IN_PROGRESS PathStep with its `USES_KU` composition and per-KU read state (read/current/upcoming) + capabilities tray (practice, apply, assessment, reflection, journal — varies by step).
4. **Ready rail / In-progress / Related** — stay collapsed (empty) until the ZPD reading-plan intelligence exists (future `UserContextIntelligence.get_ready_to_read_today`); the renderer collapses empty sections rather than inventing state.
5. **Library CTA** — links to `/explore/library`; shows the real count of published Kus (drafts are not counted).
6. **Keyboard hints** — `r` read · `w` why am I ready · `s` save · `/` search library.

**Routes:**
- `GET /explore` — reading surface shell
- `GET /explore/content` — reading plan HTMX fragment
- `GET /explore/read/{uid}` — KU reader alias (302 → `/explore/ku/{uid}`)
- `GET /explore/graph` — dedicated full-page learning graph (`calc(100vh - 220px)` tall; same `exploreGraph` Alpine component, hub mode)
- `GET /explore/library` — demoted full catalog (bento card grid, graph sidebar, same as old `/explore`). Facet bar (`render_explore_search_panel`): search box · TYPE (Ku/Path Step) · NOUS topic · dependent SUB-TOPIC cascade · SORT · "More filters" (learning level) · tag chips. Every facet is anonymous-safe (curriculum-scoped, graph-derived vocabularies), so non-registered viewers get the full bar.
- `GET /explore/library/content` — library HTMX fragment (renders the facet bar + first card page)
- `GET /api/explore/search` — filtered card grid (serves `/explore/library`); accepts `q, type, tag, nous, nous_subtopic, learning_level, sort, offset`. `type` names a catalog type (the panel sends `ku`, `path_step`; `ps` still reads; blank is both — `LIBRARY_ENTITY_TYPES`), `sort` one of the four sorts the panel offers (blank is newest first; `relevance` is not one), `learning_level` a `LearningLevel` value (blank is every level); any other word is a bare 400 and no search runs, as is an `offset` that does not read. With both types, a kind whose search failed is named at the head of the grid ("Path steps could not be searched just now.", `#library-unsearched`, polite) with no Load more, and "Nothing found in the kinds that could be searched." stands in for "No results match your search." when the other kind found nothing; a search that could not run (every kind failed, or the one type named) answers "Search is unavailable right now. Please try again." (on the first page too, `/explore/library/content`); page two and beyond answer either case with "More could not be loaded just now." and Try again for the same offset (`#library-load-more-failed`)
- `GET /api/explore/subtopics` — anonymous NOUS→sub-topic cascade fragment (`?nous=<topic>` → co-occurring sub-topics; public counterpart to the auth-gated `/search/subtopics`, but at the MERGED Ku + PathStep scope its catalog carries — `/search` narrows to the curriculum domains it returns)
- `GET /api/explore/graph` — Vis.js hub graph JSON (serves both `/explore/graph` and `/explore/library` sidebar)

**PathStep detail (`/explore/ps/{uid}`)** — reading-first column (`max-w-[760px]`, `BasePage(CUSTOM)`, no sidebar). The hero card shows the step's `description` in the paragraph under its title, and its lesson body (the `:Content` subtree) renders under **The idea**; neither stands in for the other: when the body renders nothing (no body, a blank one, only a link definition) **The idea** holds one line, "The lesson for this step is not written yet." (`tests/integration/routes/test_detail_page_description_and_body.py`). Alpine component `pathstep` (registered in `static/js/ps-detail.js`) owns progress state (`not_started → learning → read`; `mastered` is the reader's derived `MASTERED` edge and the only state shown as Completed), bookmark toggle, and deps accordion ("Blocking dependencies": each published prerequisite in the step's chain, nearest-first, one reached through another marked *Earlier prerequisite*, completed when this reader has mastered it; absent when the read fails, because its empty state says nothing blocks the step). While a row is Blocked, a step not yet started shows a disabled "N prerequisites to clear" in place of Start learning, and every start door refuses it (`PsPrerequisiteGate`). Review again shows on a step marked as read only. Signed-in readers also get the relationship graph (`EntityRelationshipsSection`), drawn over the registry's PathStep edges rather than the lateral ones, with the lateral blocking chain and alternatives grid off. Action bar shows an animated progress track + adaptive CTA: "Start learning" posts `POST /explore/ps/{uid}/progress`, and when the PS has TaskTemplates, once that lands, `POST /api/ps/{uid}/engage` (spawns activities). Mutation endpoints: `POST /explore/ps/{uid}/progress` (`state=learning|read`), `POST /explore/ps/{uid}/bookmark` (`on=true|false`), `GET /explore/ps/{uid}/applied` (HTMX fragment, signed-in readers: *How you've applied this*, one row per taught Ku with how much this learner has applied it; absent on a step teaching no Ku), `GET /explore/ps/{uid}/tasks` (HTMX fragment: tasks spawned from this PS for the current user; reloads on `ps-engaged` event). Shell and content fragment in `learning_loop_routes.py` (`explore_ps_detail` / `explore_ps_content_fragment`); mutation routes in `path_steps_ui.py`; renderer in `ui/explore/ps_detail.py`. Below the tasks section, two HTMX-loaded learning loop sections appear for authenticated users: **Exercises** (`GET /learning-loop/ps/{uid}/exercises` — exercise list with submission status) and **Submissions & Feedback** (`GET /learning-loop/ps/{uid}/submissions-and-feedback`). The embedded forms fragment (`/learning-loop/ps/{uid}/forms`) is registered but not yet surfaced on the PS page. A **Related concepts** chip-row (`GET /explore/ps/{uid}/related` — lazy HTMX fragment, PS→PS vector similarity, read-time lens, FULL tier only; absent on CORE or when no neighbour clears the threshold) links to similar PathSteps. A **Related to your next step** chip-row (`GET /explore/next-step/related` — lazy HTMX fragment, user-scoped: the viewer's readiness-ranked ZPD proximal Kus, each with Ku→Ku vector neighbours labeled "related (unordered)"; FULL tier + authenticated only, absent on CORE / anonymous / empty zone) surfaces the learner's next concepts. For TEACHER+ viewers a read-only **Activity Templates** panel (`GET /teaching/ps/{uid}/templates` — HTMX fragment in `templates_ui.py`, renderer `ui/teaching/templates_panel.py`) lists the templates attached to the step, grouped by Activity Domain; templates are authored as `_tmpl.md` files in the content vault, so the panel offers no add/edit/detach.

**Ku detail (`/explore/ku/{uid}`)** — reading-first column (`max-w-[700px]`, `BasePage(CUSTOM)`, no sidebar). Under the title, the Ku's `description` is the lead, in plain text with the PathStep hero paragraph's look; then the meta row (the reading time, and for a signed-in reader the Studying / Understood control and the pin, with a "·" only between the two); then the lesson body (the `:Content` subtree). Neither stands in for the other: the reading time counts the body, a Ku with no body shows no body section and no reading time, and one with neither a description nor a body shows one line, "Nothing is written for this idea yet." (`tests/integration/routes/test_detail_page_description_and_body.py`). Alpine component `kuReading` (registered in `static/js/ku-reading.js`) owns the status toggle (Studying / Understood) and the mastery level; the pin is `PinButton`'s own. Below the end-of-read marker: **Mastery Self-Check** (authenticated only) — the Knowledge dual-track surface (ADR-030): rate mastery (`MasteryLevel`) via segmented control → see it against the system-measured substance score. `POST /explore/ku/{uid}/mastery-checkin` (`@csrf_protected`) persists a per-(user, Ku) check-in and swaps in the gap card + trend. **Where you can apply this** (authenticated only; `GET /explore/ku/{uid}/apply` — lazy HTMX fragment) lists the reader's tasks, goals, habits, events, choices and principles linked to the Ku, by kind — hub method 3 over the cached rich context. A **Related concepts** chip-row (`GET /explore/ku/{uid}/related` — lazy HTMX fragment, Ku→Ku vector similarity, read-time lens, FULL tier only; absent on CORE or when no neighbour clears the threshold) links to similar Kus. UI: `ui/explore/ku_detail.py`, `ui/explore/ku_mastery.py`; routes in `learning_loop_routes.py`.

### `/search` — Search across your activity and knowledge

Signed in only (`adapters/inbound/search_routes.py`; UI `ui/search/components.py`); reached from the error pages' **Search** button, not from the chrome. A query box that searches as you type, over a filter bar: **Type** (the six Activity domains; blank is the page's seven kinds, the six plus Ku — `SEARCH_PAGE_ENTITY_TYPES`), **Nous** and its dependent sub-topic, **Sort**, and "More filters" (learning progress, graph relationships, semantic search, context facets); on phones the bar collapses into a "Filters" drawer. Results are top-N cards with a per-kind chip row and, from the warm context cache, a capacity strip. A search over several kinds that could not search one of them names it above what it found in a polite warning ("Tasks could not be searched just now.", `#search-unsearched`), and says "Nothing found in the kinds that could be searched." in place of "Try adjusting your filters or search terms" when the rest found nothing; a search that could not run shows "Search error: …". Routes: `GET /search` (the page), `GET /search/results` (the results fragment every control re-fires), `GET /search/subtopics` (the dependent sub-topic select). See `/docs/architecture/SEARCH_ARCHITECTURE.md`.

### `/insights` — Insights, with the hub methods' cards

The section's landing: its header row links the history and the two analytics pages — the dashboard (`/ui/analytics`) and the weekly life summary (`/ui/analytics/weekly-life-summary`), which pass `active_page="insights"`. The persisted-insight list (filter, stats, load-more) under a **"Your intelligence"** section: one card per hub method, each a lazy HTMX fragment `GET /insights/hub/{question}` (`HubQuestion`: `learn-next` → 1, `unblock-first` → 4, `synergies` → 6, `alignment` → 7, `right-now` → 8, `perception` → 9). A fragment builds `UserContextIntelligence` from the caller's cached rich context (`UserService.get_rich_unified_context`) and renders the method's record (`PathStep`, `CrossDomainSynergy`, `LifePathAlignment`, `ScheduleAwareRecommendation`, `PerceptionAnalysis`); a failed read renders the question's error card (200, never a 500), and a segment naming no question is a 404. The critical path (method 2) has no card until the LP walk lands. Routes in `adapters/inbound/insights_ui.py`; UI in `ui/insights/hub_cards.py`. See `/docs/intelligence/USER_CONTEXT_INTELLIGENCE.md`.

### `/self-checkin` — Dual-Track Self Check-In

The user-level dual-track perception-gap page (ADR-030): rate Productivity / Engagement / Decision
Quality and see each gap vs the system-measured reality. `POST /self-checkin/results`
(`@csrf_protected`) persists a check-in per rated dimension to the `:User` node and renders gap cards +
per-dimension trends. Route in `adapters/inbound/self_checkin_routes.py`, UI in `ui/self_checkin.py`
(shared gap primitives in `ui/dual_track_card.py`). The per-entity counterpart (Goals/Habits/Principles)
is a "Self-Assessment" section on each activity detail page → `POST /{domain}/dual-track/results`.

### Shared HTMX fragments (`home_routes.py`)

`adapters/inbound/home_routes.py` registers no page — only two shared fragments: `GET /api/navbar/notification-badge` (the bell's count) and `GET /api/personal-header`, the Focus+Velocity header used on all 6 Activity Domain list pages without loading the full MEGA-QUERY on the critical path.

**Two patterns for Focus+Velocity** (both in `ui/patterns/personal_header.py`):
- `personal_header(context)` — when `UserContext` is already in scope (today only the `/api/personal-header` endpoint itself)
- `personal_header_placeholder()` — everywhere else; renders an `hx-get="/api/personal-header" hx-trigger="load"` div that fills in after page render without blocking

### The Tasks+ section

One sidebar (`ui/activities/nav.py`, `ACTIVITY_SIDEBAR_ITEMS` — Today / Weekly / Monthly, the six domain rows Tasks · Goals · Habits · Events · Principles · Choices, Journal, GradeBook) on every page under it: `/today`, the calendar views (`/cal`, month/week), `/tasks`, `/goals`, `/habits`, `/events`, `/principles`, `/choices`, the periodic notes (`/journals/{entry_uid}` — the Journal row opens today's daily note via `/journals/daily`) and the GradeBook surfaces (`/gradebook`, its detail pages and the `/submit-activity-report` form — GradeBook row lit). Every one of them lights the **Tasks+** door in the chrome (`render_activity_sidebar_page` passes `active_page="activity"`); the sidebar row is the per-page light. Below `lg` the same rows are the scrolling section nav. This is the ONE sidebar that opts into the badge loader: the six domain rows carry count/health badges swapped in by `GET /api/sidebar/badges` (`adapters/inbound/sidebar_badges_ui.py`) once the desktop sidebar is on screen — never on phones. Each calendar view renders its declared membership (`VIEW_SPECS`): the month shows events alone; the week adds habits, goal milestones and high-priority tasks, with the kind legend as filter. `GET /profile` is a 404 — the personal-overview hub is retired (`docs/roadmap/done/tasks-plus-one-chrome.md`); only `/profile/shared` remains under that prefix.

### `/profile/shared` — Shared

Two sides (Submit & Share arc R7). **Shared with you**: every `UserEntry` (and `FormSubmission`) the share links name the viewer for — a person share (`SHARES_WITH`) or a share with an active group they belong to or own (`SHARED_WITH_GROUP`) — as the R6 card: title, description, from (the owner), date, the "Shared with you" badge, the derived review badges ("Revised after feedback" / "Reviewed · Teacher|AI" — `ui/gradebook/review_badges.py`, derived by the list read through `build_review_standing_subquery`, never stored; ADR-088 §1, R2), via chips ("directly" / the group names) and an Open link to `/gradebook/{uid}` (the recipient card). Never feedback: reports, revision requests and activity reports live in the GradeBook (R3). A FilterBar (Type · Shared by · Via, options derived from the live list) narrows the cards server-side through the `/profile/shared/list-fragment` HTMX fragment. **Your wall**: the viewer's own shared entries, one row per entry with its review badges and an audience chip per person and group, each with × Stop sharing (`POST /api/user-entries/{uid}/unshare`, which swaps the row); visible to its owner only. Sharing itself happens on the entry's page: the Share button on `/gradebook/{uid}` (and the exchange thread's per-version "Share →" link) opens a panel HTMX-loaded from `/gradebook/{uid}/share-panel` — candidate groups and co-members as checkboxes — posting to `POST /api/user-entries/{uid}/share`; a new person share rings the recipient (`shared_with_you`). Reached from the inbox icon in the top navbar (next to the bell). View in `ui/profile/shared_view.py`; route in `adapters/inbound/user_profile_ui.py`.

---

## Section Landings and Sub-Pages

### `/gradebook`

THE received-feedback page (3→1 collapse, feedback-loop UX arc 2 C1+C2) — one exchange line per exercise, newest activity first: exercise title, derived status (**Waiting** / **Feedback received** / **Revision requested** — `ExchangeStatus.derive`), latest-activity date, source of the latest feedback (Teacher/AI), and lineage counts; each line opens its `/exchange` thread. Lines are keyed by the entries' turn-in snapshot (`UserEntry.turn_in_exercise_uid` / `turn_in_exercise_title`, stamped by the writer), so an exchange outlives its exercise: a deleted exercise's line stays, titled from the snapshot and badged **Exercise removed** (Submit & Share arc R12). Status chips + a Source select filter server-side through the `GET /gradebook/lines` HTMX fragment (one summary read: `get_student_exchange_summaries`, `_UserEntryReportQueryMixin`). Two conditional groups render below only when non-empty: **Activity reports** (flat list; request form at `/submit-activity-report`, which also holds the "Ask for a personal review" card — a person's review, answered later in this group) and **Other feedback** ("Feedback on work that isn't tied to an exercise." — reports on entries that are not turn-ins, R13). Route in `adapters/inbound/user_entry_ui.py` (`gradebook_page`); view in `ui/gradebook/summary.py`. The page renders under the **Tasks+ sidebar** (`render_activity_sidebar_page`, GradeBook row lit) — it has no sidebar of its own; the header's "Request activity report" action opens `/submit-activity-report`, which renders under the same sidebar. An exchange whose latest entry is a post-feedback revision not yet shared carries the "Share your revised work" nudge beneath its line (ADR-088 §1, R2): `/gradebook/{entry_uid}?share=1&preselect=reviewers` opens the entry's page with the Share panel open and the groups the entry was submitted to for feedback checked (`latest_entry_revised_after_feedback` / `latest_entry_shared` on `StudentExchangeSummary`, derived by the summaries read).

The former list pages `/entry-reports`, `/activity-reports`, `/revised-exercises` are deleted (One Path Forward); their detail routes remain and render under the Tasks+ sidebar with the GradeBook row lit:

- `/entry-reports/detail?uid=` — full report content with outcome badge + revision link. An owner read (ADR-088 §3): the student the report was written for; anyone else — the authoring teacher included — gets the rendered not-found page at a real 404.
- `/activity-reports/detail?uid=` — activity report detail (HTMX-loaded body); a calendar-period report shows its period, whether it is partial, and a "Regenerate" form (POST `/activity-reports/for`).
- `POST /activity-reports/for` (CSRF, `time_period` token) — mints one calendar period's report: the detail page's "Regenerate"; a refusal (the per-period cooldown) renders the period prompt with the reason. The month/week toolbar's "Report for September" / "Report for W37" pill opens the request form, `/submit-activity-report`.
- `/revised-exercises/detail?uid=` — revision instructions with feedback points + submit link. For the teacher who sent it and the student it is addressed to (`get_visible_to_user`, `OWNER_OR_ADDRESSEE`, ADR-085 §2); anyone else, and a uid that names nothing, gets the rendered not-found page at a real 404.

The `/gradebook/{uid}` route is viewer-aware (Submit & Share arc R6, ADR-088 §3): one audience read (`read_visibility` `OWNER_OR_AUDIENCE`) admits the owner and whoever the share links name — a direct `SHARES_WITH`, or membership / ownership of an active group the entry is `SHARED_WITH_GROUP` to — and anyone else gets the rendered not-found at a real 404. A recipient sees the card in `ui/gradebook/recipient_card.py` (title, description, from, date, a "Shared with you" badge beside the derived review badges — "Revised after feedback" / "Reviewed · Teacher|AI", read by `ReportRelationshipService.get_entry_review_standing` after the audience read admitted the viewer — and "Open file (.md)" → `/gradebook/{uid}/download`, which serves the title, description and body as `text/markdown` behind the same read) and never the status, the processed body, feedback or the exchange. The owner's page renders submission detail for the `UserEntry` — including a fulfills-exercise badge (read from the turn-in snapshot: the live exercise's title while it exists, the snapshotted title plus an **Exercise removed** badge once it is deleted) with a "View exchange thread →" link, a "Request AI feedback" button (submission owner, FULL tier — posts to `POST /api/exercises/report`), the entry's knowledge chips when it is on a grounded pipeline (`Pipeline.grounds_knowledge`: knowledge and activity notes — "Knowledge in this note", `EntryKnowledgeChips`, the read `/journals/{entry_uid}` uses; × only on an inferred chip, nothing when it has none, a failed read said; never on the recipient card), and a "Map of Content" card section when the entry has outgoing `ORGANIZES` edges (emergent MOC, drawn by vault `moc: true` ingestion) — children link to their per-type detail pages via `ui/patterns/entity_links.py`.

### `/exchange?exercise={uid}[&student={uid}]`

Read-only exchange thread (feedback-loop UX arc C5) — one (student, root exercise) exchange rendered chronologically: submissions (all revisions, including entries against a `RevisedExercise`), feedback reports, and revision requests (labelled with `EntityType.REVISED_EXERCISE`'s display name, "Revision request"), each linking to its existing detail/action surface per viewer (student → `/gradebook/{uid}` / `/entry-reports/detail`; teacher → `/teaching/review/{uid}`). The chain is keyed by the entries' turn-in snapshot, so the thread opens after the exercise is deleted — the header shows the snapshotted title with an **Exercise removed** badge and no exercise link (Submit & Share arc R12); not-found means the student has no turn-in against that uid. The viewer reads their own exchange; `student=` requires the live TEACHER role plus the exchange gate — the student in an ACTIVE owned group, or a feedback request filed with the viewer directly (`SUBMITTED_TO_TEACHER`, ADR-088 §9) — and the teacher-mode chain shows only entries that ask the viewer (`asks_teacher`; a multi-class student's other classroom and other work stay invisible). Every denial serves the same rendered not-found page with a real HTTP 404 (404-not-403). Entry points: the Shared-With-Me card's exercise subject link, `/gradebook/{uid}`, the `/teaching/review/{uid}` fragment, and the learning-loop PS submissions rows. Route: `adapters/inbound/exchange_ui.py`; renderer: `ui/learning_loop/exchange_thread.py`.

### `/library`

MOC root page (no sidebar) — four cards linking to the four Library sub-pages. Defined in `adapters/inbound/library_ui.py` (`library_moc`). Child pages use `SidebarPage` with Library sidebar; nav defined in `ui/library/nav.py`.

- `/library/exercises` — exercises assigned via group membership, with submission and feedback status.
- `/library/resources` — admin-curated content (books, talks, films, podcasts, articles).
- `/library/resources/get?uid=…` — per-Resource descriptor page (reading-first BasePage, no sidebar). **Public** (Resource is SHARED/CURATED) — the citation click destination for the CITES_RESOURCE chips on PathStep/Ku detail pages; carries the external "Open source →" link.
- `/library/ku` — user's bookmarked atomic knowledge units.
- `/library/path-steps` — user's enrolled path steps.

### `/submissions`

MOC root page (no sidebar) — five cards linking to the five Submissions sub-pages. Defined in `adapters/inbound/user_entry_ui.py` (`submissions_moc`). Child pages use `SidebarPage` with Submissions sidebar; nav defined in `ui/workbench/nav.py`.

- `/submissions/submit` — the Submit page: an optional Title, "Ask for feedback?" (Teacher — with or without an exercise — / AI — only with one — / No), "Share with" (collapsed: the student's groups and co-members, Portfolio coming-soon), the file. `?exercise_uid=` names the exercise the turn-in answers (+ `from_ps`). The one Submit route.
- `/submissions/journal` — journal file-upload UX (Processing → Source → Browse → Process); alternative entry point to `/journals`.
- `/submissions/sync` — Obsidian bidirectional sync (primary personal-data ingestion path). Shows the privacy wall ("What SKUEL can see"): the exact vault folders a sync may read, from the live allowlist via `VaultReconciler.describe()`; users without a personal vault get a "no vault configured" note instead of the sync button. A secondary "Preview sync" button (`/settings/vault/preview`) reports what a sync WOULD do — ingest/delete counts with vault-relative examples — without writing anything (dry run; shares the sync consent gate). HTMX POST targets remain at `/settings/vault/sync`, `/settings/vault/preview`, and `/settings/vault/consent`.
- `/submissions/history` — exercise submissions with feedback status, view, and delete.
- `/submissions/knowledge` — knowledge notes (`pipeline: knowledge` entries) with their knowledge chips; each chip links to its reading page (Ku or PathStep), and a chip the grounding pass inferred carries a per-chip remove (`POST /api/user-entries/grounding/remove`, which refuses a link the owner named — the text is where it is unnamed) — the review surface for eager grounding writes. Renderer in `ui/user_entry/knowledge_notes.py` (the same chip `/journals/{entry_uid}` and the owner's `/gradebook/{uid}` show).

All five sub-pages use the Submissions sidebar (Sync → Exercise → Journal → History → Knowledge).

---

## Teaching

Teaching child pages (Students, Groups, Review Queue, Forms) use `SidebarPage` with Teaching sidebar; nav defined in `ui/teaching/nav.py`.

### `/teaching/review/{uid}` — Review a Submission

The page a `submission_for_review` bell opens: a shell that loads `/teaching/review/{uid}/content`, gated by the entry's feedback request (`SUBMITTED_TO_GROUP` an active group the teacher owns, or `SUBMITTED_TO_TEACHER` the teacher — anything else is "Submission not found."). It renders the review body the per-student panel (`/api/teaching/review/{uid}/panel`) also renders: the student's work in their words with "`<exercise>` · v`<N>`", the feedback history, and the actions the status allows — feedback (`.md` upload) and a revision request from submitted/active, Approve from revision_requested, nothing on a superseded copy. Routes in `adapters/inbound/teaching_ui.py` / `teaching_api.py`.

### `/teaching/queue` — Review Queue

Two link-tab views over the SAME student-scoped queue query (`get_review_queue_by_groups` — one collapse rule, per-entry feedback-request gate (`asks_teacher` — an owned active group, or the teacher directly), one card per entry however many of the teacher's classes it was submitted to): **Needs review** (default; statuses submitted/active) and **Waiting for resubmit** (`?view=waiting`; status `revision_requested` — feedback-loop UX arc 2, C3). A resubmit supersedes the revision-requested copy in its lineage, automatically moving the exercise from Waiting back to Needs review. The per-student page's Needs Review / Revision Requested buckets read the same two scoped queues, so the surfaces never disagree. Routes in `adapters/inbound/teaching_ui.py`.

### `/teaching/forms`

Teachers view FormTemplate submissions — template list with counts, per-template submission list with user names, and read-only submission detail. Routes in `adapters/inbound/teaching_forms_ui.py`.

A search box under the title (hidden when there are no templates) searches the templates' titles and instructions as the teacher types: it fetches the list's content from `GET /teaching/forms/list-fragment?q=`, which also replaces the address with `/teaching/forms?q=…`, and the page reads the same `?q=`, so a reload, a bookmark or an Enter without JS draws the same list. One loader answers both: a blank query lists the templates (the newest 200), a match is preceded by "N templates match “q”" (when the search answers its limit of 200, "Showing the first 200 templates that match “q”"), no match says "No form templates match “q”." with a "Clear search" link, and a search that could not run shows the banner "Could not search form templates. Please try again." (200), never an empty list. The submission badge counts the caller's classrooms (every classroom for an admin), in a search as in the list. Both routes are GET only and TEACHER and above; a query longer than 200 characters is searched as its first 200.

### `/teaching/students/{uid}` — Individual Student Hub

Classroom-gated (the student in an active group the teacher owns): a learner who reached the teacher by a direct request alone (`SUBMITTED_TO_TEACHER`, ADR-088 §9) is neither listed in `/teaching/students` nor opened here — the teacher works those requests from the review queue.

Nested hub (no sidebar) with 4 HTMX-loaded preview blocks (Needs Review, Revision Requested, Completed, KU Progress) showing actual submission/KU data inline via `/api/teaching/students/{uid}/{section}/preview`, linking to `/teaching/students/{uid}/submissions?tab=...` (Alpine section switching with student-specific sidebar).

**Exercises page** shows exercises from two sources merged by `ExerciseService.get_student_exercises_with_status()`:

1. `scope=assigned` exercises via `SHARED_WITH_GROUP` group membership
2. `scope=personal` exercises linked via `HAS_EXERCISE` to PathSteps the user is `IN_PROGRESS` in

Inline submission/feedback status pills (Not Submitted / In Progress / Submitted / Feedback Available / Revision Requested) and context-sensitive action links. "In Progress" reflects the vault exercise channel: a living vault entry declares the exercise via its `fulfills_exercise_uid` intent property with no turn-in edge yet — its action link ("View Entry →") opens the living entry at `/gradebook/{uid}`. A filed turn-in outranks declared intent (the living entry keeps its intent property forever). Exercise titles link to `GET /exercises/get?uid=` (student detail page with Submit + Download buttons; Markdown download via `GET /api/exercises/md?uid=`, renderer at `adapters/outbound/exercise_renderer.py`).

- **Ku tab** — only the user's bookmarked (PINNED) Ku
- **Path Steps tab** — only enrolled (IN_PROGRESS) steps
- **Resources tab** — `Resource` entities (admin-curated books, talks, films)

---

## Study

### `/journals`

Journal domain. The file/audio door is a zero-persistence workshop (ADR-073); the typed **discussion** door persists owner-private `:ConversationSession` + turns for revisit/continue (ADR-078) — understanding-agnostic (no `UserEntry`). Landing at `/journals`. Routes in `adapters/inbound/journals_routes.py`; UI in `ui/journals/__init__.py` + `ui/journals/chat_page.py`.

**FOUNDER tier** (`linguistic76`) — full three-stage DNWF. STANDARD tier sees a placeholder.

**Routes:**
- `GET  /journals` — tier-aware 3-column landing (collapsible journal sidebar · chat input · upload panel — below `lg` an overlay from the right, opened by the header's Upload button; `BasePage(CUSTOM)`, no Tasks+ sidebar). The sidebar carries the **revisit list** of the user's past discussions (ADR-078, owner-private) plus the "New Journal" reset
- `POST /journals/start` — open a discussion on typed text (both tiers; companion voice, user leads); returns the response **inline** (`HX-Retarget` `#journal-workspace`) and persists an owner-private `:ConversationSession` + opening turn pair (ADR-078 — revisit/continue) but **no `UserEntry`**, no redirect. FOUNDER source panel (canon-shelf checkboxes + vault toggle) grounds from message one
- `GET  /journals/discussion/{session_id}` — **continue** an owned discussion: rehydrate `#journal-workspace` from stored turns + restored source selection (404-not-403 on a non-owner)
- `POST /journals/discussion/{session_id}/delete` — delete an owned discussion (session + all turns); removes the revisit-list row (`@csrf_protected`)
- `GET  /journals/discussion/{session_id}/export` — download an owned discussion as a markdown transcript (a user-ownable copy, not a vault read-back)
- `POST /journals/discussion/{session_id}/rename` — inline-rename an owned discussion; re-renders the revisit-list row (`@csrf_protected`)
- `POST /journals/upload` — file/multi-file upload; transcribes/compiles to the user's own `je_out/` folder and returns an inline download fragment (no `UserEntry`). FOUNDER audio → transcript review → Scribe
- `POST /journals/folder-process` — batch-process `je_in/` → `je_out/` (shares the upload batch engine)
- `POST /journals/suggest-activities` — inert "Suggested activities" panel; takes reflection content in the body (no stored entry)
- `GET  /journals/daily` — today's daily note (find-or-create + redirect); the Tasks+ sidebar's Journal row, resolved at click time
- `GET  /journals/daily/{date}` · `GET  /journals/weekly/{year}/{week}` · `GET  /journals/monthly/{year}/{month}` · `GET  /journals/quarterly/{year}/{quarter}` · `GET  /journals/yearly/{year}` — find-or-create the period's note (`UserEntryService.ensure_periodic_note` owns the UID scheme), then redirect to it. Declared **above** the `{entry_uid}` catch-all (FastHTML resolves in declaration order); an out-of-range quarter/year degrades to the current one rather than 500ing.
- `GET  /journals/{entry_uid}` — **periodic-notes-only** (`entry_kind` ∈ `PERIODIC_NOTE_KINDS`: daily, weekly, monthly, quarterly, yearly) → `PeriodicNotePage` inside the **Tasks+ sidebar page** (`render_activity_sidebar_page`, Journal row lit, `max-w-none`): the note editor with the **period navigator** to its right (under it below `lg`) — a ← Calendar link, a mini month grid whose day cells open daily notes and whose leading ISO-week rail opens weekly notes (the same two doors the full month grid carries), and below it a **period rail** — one row per period kind (daily → yearly, the note's own row marked current), each opening that period's note and stepping to its neighbours with ‹ › arrows. The rail is the in-note door to every period; the top-level door is the sidebar's Journal row (the navbar carries no note door). No planning panel — the period's entities are read on the calendar views and Today. A note on a grounded pipeline (`Pipeline.grounds_knowledge`: activity and knowledge notes) shows its knowledge links as chips under the editor ("Knowledge in this note", `EntryKnowledgeChips` from `ui/user_entry/knowledge_notes.py`; a graph read in both tiers; × only on an inferred chip; nothing shown when it has none). Any non-periodic uid → 404 (discussions are served by `/journals/discussion/{session_id}`, not this route).
- `GET  /journals/je-out/{filename}` — download a flat `je_out/` file (`.md`/`.txt`; single-user-local, path-containment-guarded)
- `POST /journals/follow-up` — reply to an AI response, keeping the session's canon/vault scope; branches on `session_id` (session-backed reads/appends turns from Neo4j; file/audio doors keep the stateless accumulator) (`@csrf_protected`)
- `POST /journals/stage1` — Stage 1 Scribe: faithful structural record of the raw entry (FOUNDER file/audio door) (`@csrf_protected`)
- `POST /journals/stage2` — Stage 2 Thought Partner: evaluative + reflective response across four roles (`@csrf_protected`)
- `POST /journals/stage3` — Stage 3 What Is Related: proposed graph connections (`@csrf_protected`)

Stages 1–3 and follow-up return HTMX fragments that swap `#journal-workspace` inline on `/journals`. `JournalService` (`core/services/journal/`) reads instruction files from `data/instructions/` and builds stage-specific system prompts. FULL tier only (requires `llm_caller`); returns an error fragment when `INTELLIGENCE_TIER=core`. File/DNWF compiled output is written to the user's own flat `je_out/` folder and surfaced as a download — nothing is persisted to Neo4j (ADR-073). Typed **discussions** persist to the owner-private `ConversationService` store (ADR-078) for revisit/continue — understanding-agnostic (never a `UserEntry`, embedding, or search entry).

### `/tasks`, `/goals`

Read-focused views with cross-domain connections, detail pages, and `EntityRelationshipsSection`. On a task's detail page (`/tasks/detail?uid=`), a knowledge link the grounding pass inferred is marked with its confidence and carries a remove (`POST /api/tasks/grounding/remove`, answered over HTMX with the Connections section read again); the list card shows it as any other link. Other activity data viewed via ActivityReport in the GradeBook's Activity reports group (`/gradebook`).

### `/path-steps`

Lists all PathSteps as badge-labeled rows (HTMX fragment at `/path-steps/content`). Rows the session user is enrolled in (`IN_PROGRESS` edge) carry an additional "Enrolled" badge; the list itself is anonymous-readable. Clicking a PathStep navigates to `/explore/ps/{uid}` — the merged discovery/detail page with learning-state actions and the engagement flow.

### `/lp/{uid}`

The one learning path detail page, reached from `/learning-paths`, search, and the pathways cards. Public and shell-first (`/lp/{uid}/content`): the path's header (difficulty, hours, step count, path type), the **step tree** — path → steps → Kus, read-only; the page renders the steps (each linking `/explore/ps/{uid}`), each step's Kus lazy-load from `GET /api/lp/{uid}/children` and link `/explore/ku/{uid}` — the learning outcomes, and the path's lateral relationships. Beside the title: a signed-in learner's progress (enrolled) or **Enroll** (`POST /api/pathways/enroll/{uid}`, which redirects back here), a sign-in link for an anonymous visitor; a step the learner has mastered carries a Mastered badge. A uid that names no learning path answers 404 from the content fragment.

Other curriculum sub-pages (`/learning-paths`, `/exercises`) use `BasePage(STANDARD)`.

---

## Settings

### `/settings`

The account page — the avatar's destination at every width (`page_key="settings"`). Renders first, outside any HTMX fragment or `x-cloak`, the chrome rows the top bar drops below its breakpoints: the sign-out row (`sm:hidden`) and the role-gated Admin / Teaching rows (`lg:hidden`, `role_nav_rows()`); then the Account card (the display name, with its own Save: `POST /api/user/display-name` answers with the card re-rendered, and the top bar's avatar takes the new name's first letter on the next page); then the preferences editor (learning, scheduling, notifications, display, goals — HTMX-loaded from `/settings/content`, saved via `/settings/save`). Links to `/settings/devices`. Shell in `ui/settings/page.py`; Account card in `ui/settings/account.py`; preferences in `ui/settings/preferences.py`; route in `adapters/inbound/settings_routes.py`.

### `/settings/devices`

Vault-agent device management (ADR-075): list enrolled devices (name, enrolled/last-seen, revoked state), generate a one-time pairing code (shown once), and revoke devices — revocation closes the device's live `WS /ws/agent` session. `BasePage`. Route in `adapters/inbound/device_routes.py`.
