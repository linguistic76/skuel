#!/usr/bin/env python3
"""
Stale Name Scanner
==================

Scans documentation code blocks for deprecated identifiers that have been
renamed or deleted as SKUEL evolves.

Only checks fenced ``` code blocks and inline `backtick` spans — not prose —
to avoid flagging legitimate historical descriptions.

Fence boundaries come from ``scripts/health/markdown_fences``, the CommonMark-backed
walker shared with ``dead_doc_links.py``. See ``extract_code_segments`` for the two
coordinate rules it fixed.

Two exemption tiers — each audited so an exemption that hides nothing is itself a
finding (SKUEL026 discipline):

  * ``ALLOWED_OCCURRENCES`` — a counted set of hits for one identifier at one line in
    one otherwise-scanned doc. The surgical tier: an ADR before/after table, a
    searchable import string, a frozen snippet inside a maintained migration guide.
    Anchored on line AND count, so a new stale mention (new line, or extra hit on the
    same line) is still reported.
  * ``SKIP_FILES`` — one whole file, the scanner's own documentation. Stays narrow.

There is deliberately no directory-scope exclusion: no subtree here is uniformly frozen
(migration guides get maintained and rename-swept), so blinding one wholesale would hide
real drift. Frozen snippets get occurrence-level allowances instead (Codex, PR #988).

Usage:
    uv run python scripts/health/stale_names.py
    uv run python scripts/health/stale_names.py --verbose
    uv run python scripts/health/stale_names.py --list   # Print the full RENAMED/DELETED tables
"""

import re
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

# scripts/health/ is not a package — these modules are run as scripts, so the sibling
# import resolves at runtime via sys.path[0] but not for MyPy (matches the same ignore
# in tests/unit/scripts/test_dead_doc_links.py).
from markdown_fences import iter_code_fence_blocks  # type: ignore[import-not-found]

from core.utils.terminal_colors import Colors

ROOT = Path(__file__).parent.parent.parent  # /home/mike/skuel/app

SCAN_DIRS = [
    ROOT / "docs",
    ROOT / ".claude" / "skills",
    ROOT / "CLAUDE.md",  # also check the main instructions file
]

# ── Renamed identifiers ──────────────────────────────────────────────────────
# "old_identifier": "replacement"
#
# Keep this up-to-date as SKUEL evolves.  When a rename is confirmed and all
# code + docs are updated, move the entry to the archive comment at the bottom.
#
RENAMED: dict[str, str] = {
    # The default chat model has one name, beside the other model defaults (`core/constants.py`).
    "DEFAULT_CHAT_MODEL": "LLMDefaults.CHAT_MODEL",
    # Every backend carries the one locked rewrite (`CrudOperations`); no backend has its own.
    "rewrite_choice_under_lock": "rewrite_under_lock",
    # The row carries each taught Ku's title as well as its uid.
    "PsTaughtKuUidRow": "PsTaughtKuRow",
    # The supersede predicate moved to the learning-loop fragments module (public).
    "_SUPERSEDED_COPY": "SUPERSEDED_COPY",
    # The review-write gate admits a direct request too (ADR-088 §9) — its name says
    # what it checks: the entry asks this teacher.
    "verify_teacher_has_group_access": "verify_entry_asks_teacher",
    "_verify_teacher_has_group_access": "_verify_entry_asks_teacher",
    # EntityType enum values (Feb–Mar 2026)
    "EntityType.CURRICULUM": "EntityType.PATH_STEP",
    "EntityType.ARTICLE": "EntityType.PATH_STEP",
    "EntityType.AI_FEEDBACK": "EntityType.ACTIVITY_REPORT",
    "EntityType.FEEDBACK_REPORT": "EntityType.ENTRY_REPORT",
    # Submission/Report hierarchy refactoring (Mar 2026) → UserEntry collapse (Apr 2026)
    "EntityType.SUBMISSION": "EntityType.USER_ENTRY",
    "EntityType.JOURNAL": "EntityType.USER_ENTRY",
    "EntityType.SUBMISSION_REPORT": "EntityType.ENTRY_REPORT",
    # Journal domain extraction (Mar 2026) → UserEntry collapse (Apr 2026)
    "EntityType.JOURNAL_SUBMISSION": "EntityType.USER_ENTRY",
    "EntityType.JOURNAL_REPORT": "EntityType.USER_ENTRY",
    "JournalSubmission": "UserEntry (pipeline=transcribe_and_structure)",
    "JournalReport": "UserEntry (TRANSFORMS output)",
    "JournalSubmissionDTO": "deleted — the model is UserEntry; entities have no DTO (ADR-092)",
    "JournalReportDTO": "deleted — the model is UserEntry; entities have no DTO (ADR-092)",
    # Class renames (Feb–Mar 2026)
    "AiFeedback": "ActivityReport",
    "KuTaskCreateRequest": "TaskCreateRequest",
    "KuAnalyticsEngine": "TaskKnowledgeAnalyzer",
    "AnalyticsEngine": "TaskKnowledgeAnalyzer — core/services/tasks/task_knowledge_analyzer.py",
    "ActivityReviewService": "ActivityReportService",
    "ActivityReviewOperations": "ActivityReportOperations",
    "SubmissionsSharingService": "UnifiedSharingService",
    # Old enum type names (pre entity_enums split, Feb 2026)
    "KuStatus": "EntityStatus",
    "KuType": "EntityType",
    # ORGANIZES operations are the `organization` slot of the PathStep facade;
    # KuService has no such slot.
    "KuOrganizationService": "PsOrganizationService (PsService.organization)",
    # The one user-state object is UserContext (core/services/user/unified_user_context.py),
    # built by UserContextBuilder.build() / build_rich(); no class carries the module's name.
    "UnifiedUserContext": "UserContext (built by UserContextBuilder.build() / build_rich())",
    # user_uid is a field of UserOwnedEntity; a bare Entity has no such member — gate with
    # isinstance(e, UserOwnedEntity) (core/models/entity.py § USER OWNERSHIP).
    "Entity.user_uid": "UserOwnedEntity.user_uid (isinstance-gate a bare Entity)",
    # The cross-domain edge vocabulary is a property of the registry's per-domain config
    # (core/models/relationship_registry.py, the {DOMAIN}_CONFIG instances), not of
    # core/services/domain_config.DomainConfig.
    "DomainConfig.cross_domain_relationship_types": (
        "DomainRelationshipConfig.cross_domain_relationship_types (core/models/relationship_registry.py)"
    ),
    # UserContext field renames (Mar 2026 — entities_rich unification)
    "active_tasks_rich": 'entities_rich["tasks"]',
    "active_goals_rich": 'entities_rich["goals"]',
    "active_habits_rich": 'entities_rich["habits"]',
    "active_events_rich": 'entities_rich["events"]',
    "active_choices_rich": 'entities_rich["choices"]',
    "active_principles_rich": 'entities_rich["principles"]',
    "activity_rich": "entities_rich",
    "populate_rich_fields": "populate_entities_rich",
    # build_rich() parameter rename (Mar 2026). Deliberately NOT a bare "time_period="
    # key: only UserContextBuilder.build_rich() renamed the parameter — time_period is
    # still live elsewhere (the {time_period} placeholder in
    # core/prompts/templates/activity_feedback.md and its render examples, and
    # ProgressReportGenerator.generate(time_period=...)).
    # LIMITATION (Codex, PR #986): this is a best-effort single-line literal — the
    # per-line substring matcher cannot relate `build_rich(` and `time_period` across
    # keyword spellings (`user_uid=...`) or multiline calls, so those slip through.
    # Context-aware matching needs the scanner redesign tracked on #983.
    "build_rich(user_uid, time_period": "build_rich(user_uid, window",
    # Method renames (Submissions rename, Feb 2026)
    "list_reports": "list_submissions",
    "get_recent_reports": "get_recent_submissions",
    # Old module-level class rename (Privacy refactor, Mar 2026)
    "class Feedback(": "class EntryReport(",
    # Old import paths (post ku/ monolith dissolution, Feb 2026)
    "from core.models.ku.ku_enums import": "from core.models.enums.entity_enums import (or domain-specific enums file)",
    "from core.models.ku import": "from core.models.ku.ku import Ku (package __init__ does not re-export)",
    # Old report domain imports (Reports→Submissions, Feb 2026)
    "from core.services.reports": "from core.services.report or core.services.user_entry",
    "from core.models.reports": "from core.models.report or core.models.user_entry",
    # Old ActivityDataReader (absorbed into UserContext, Mar 2026)
    "ActivityDataReader": "UserContextBuilder.build_rich() — ActivityDataReader absorbed",
    "ActivityData(": "ActivityData frozen dataclass deleted — data now in UserContext",
    # daisy_components (decomposed Feb 2026)
    "from ui.daisy_components import": "from ui.<module> import  (daisy_components decomposed)",
    "daisy_components": "focused ui/ modules (decomposed Feb 2026)",
    # Old component imports (components/ deleted Feb 2026)
    "from components.": "from ui.<domain>.views import  (components/ deleted)",
    # Feedback→Report rename (Mar 2026)
    "from core.services.feedback": "from core.services.report",
    "FeedbackService": "EntryReportService",
    # SubmissionReport→ExerciseReport→EntryReport rename (Mar 2026 → ADR-069 Jun 2026)
    "SubmissionReportService": "EntryReportService",
    "SubmissionReportOperations": "EntryReportOperations",
    "FeedbackRelationshipService": "ReportRelationshipService",
    "ProgressFeedbackGenerator": "ProgressReportGenerator",
    "progress_feedback_generator": "progress_report_generator",
    # UserEntry collapse (ADR-054, April 2026) — SKUEL018
    "EntityType.EXERCISE_SUBMISSION": "EntityType.USER_ENTRY (pipeline=teacher_review)",
    "EntityType.JE_INPUT": "EntityType.USER_ENTRY (pipeline=transcribe_and_structure)",
    "EntityType.JE_OUTPUT": "EntityType.USER_ENTRY (produced via TRANSFORMS edge)",
    "NeoLabel.EXERCISE_SUBMISSION": "NeoLabel.USER_ENTRY",
    "NeoLabel.JE_INPUT": "NeoLabel.USER_ENTRY",
    "NeoLabel.JE_OUTPUT": "NeoLabel.USER_ENTRY",
    "ProcessorType": "Pipeline (core/models/enums/pipeline.py)",
    "JournalOutputService": "UserEntryProcessingService",
    "SubmissionsProcessingService": "UserEntryProcessingService",
    "from core.services.submissions": "from core.services.user_entry",
    "from core.services.journal": "from core.services.user_entry",
    "from core.models.submissions": "from core.models.user_entry",
    "from core.models.journal": "from core.models.user_entry",
    "from core.events.submission_events": "from core.events.learning_loop_events",
    "from core.events.journal_events": "from core.events.learning_loop_events",
}

# ── Deleted identifiers ──────────────────────────────────────────────────────
# "deleted_identifier": "explanation / what replaced it"
DELETED: dict[str, str] = {
    # A user-authored entry is annotated as UserEntry; a uid is a UserUID or an EntityUID.
    "SubmissionEntity": "deleted — annotate with UserEntry (core/models/entity_types.py keeps ActivityEntity, CurriculumEntity, ReportEntity)",
    "JournalEntity": "deleted — annotate with UserEntry",
    "KuEntity": "deleted — annotate with Ku",
    "TaskUID": "deleted — core/models/type_hints.py types a uid as UserUID or EntityUID",
    "SessionUID": "deleted — core/models/type_hints.py types a uid as UserUID or EntityUID",
    # The sync preview reads a refused file from the sync's own parse stage.
    "file_vault_refusal": "deleted — the preview runs the parse stage (UnifiedIngestionService.parse_verdicts), which applies vault_policy.vault_refusal",
    # Nothing reads a domain's mastery tracking from its config: a learner's mastery is
    # their own edges, read by the services that need it.
    "supports_user_progress": "deleted — DomainConfig carries no progress flag; mastery is the learner's edges",
    # One lateral service reads a task's blockers, for every domain.
    "get_blocking_tasks": "deleted — LateralRelationshipService.get_blocking_chain reads a task's blockers",
    # A per-domain <Domain>Relationships dataclass reads an entity's links, its fields named.
    "DomainRelationships": "deleted — use <Domain>Relationships.fetch() (TaskRelationships and siblings)",
    "ExtendedRelationshipConfig": "deleted — DomainRelationshipConfig (core/models/relationship_registry.py) is the config",
    "PathAwareTypeSpec": "deleted — PATH_AWARE_TYPE_MAP (core/services/relationships/path_aware_factory.py) maps a domain to its type",
    "CrossContextSpec": "deleted — CROSS_CONTEXT_TYPE_MAP (core/services/relationships/path_aware_factory.py) maps a domain to its type",
    "PlanningMethodSpec": "deleted — nothing read it",
    # PathStep intelligence reads through its own backend; the query port's adapter is
    # Neo4jQueryExecutor.
    "GraphQueryExecutor": "deleted — PsIntelligenceService reads through PsIntelligenceBackend; the query port's adapter is Neo4jQueryExecutor",
    "_substance_calculator": "no such attribute — substance is scored by core/services/knowledge/user_substance.py",
    # Processors nothing read (core/utils/processor_functions.py).
    "extract_field_list": "deleted — no reader; write a named processor where one is needed",
    "extract_uids_set_filtered": "deleted — no reader; extract_uids_set is the live set read",
    "extract_single_value": "deleted — no reader; extract_single_int is the live single-field read",
    "extract_dict_from_records": "deleted — no reader; extract_dict_from_first_record is the live dict read",
    "extract_total": "deleted — no reader; extract_single_int('total', 0) builds it",
    "extract_deleted_count": "deleted — no reader; extract_single_int('deleted_count', 0) builds it",
    # No such relationship services: KU, PS and LP are built on UnifiedRelationshipService
    # (curriculum_domain_config.py).
    "LpRelationshipService": "no such class — LpService.relationships is a UnifiedRelationshipService",
    "LsRelationshipService": "no such class — PsService.relationships is a UnifiedRelationshipService",
    "MocRelationshipService": "no such class — ORGANIZES operations are PsService.organization",
    "KuGraphService": "no such class — KuService.relationships is a UnifiedRelationshipService",
    "calculate_motivational_strength": "no such method on any LP service",
    # No such UnifiedRelationshipService methods; none is defined anywhere.
    "get_actionable_for_user": "no such method — get_blocked_for_user is the one UserContext method on UnifiedRelationshipService",
    "get_learning_related_for_user": "no such method on UnifiedRelationshipService",
    "get_goal_aligned_for_user": "no such method on UnifiedRelationshipService",
    "get_path_aware_entity": "no such method — create_path_aware_entity builds one from a raw row",
    "get_by_semantic_type": "no such method — find_by_semantic_filter reads semantic edges",
    "calculate_semantic_score": "no such method on UnifiedRelationshipService",
    "analyze_cross_domain_connections": "no such method — get_cross_domain_context is the read",
    # Task request models no route bound, and the bases only they inherited.
    "TaskResponse": "deleted — a route returns Result[Task]; @boundary_handler serializes it (jsonable_content)",
    "TaskListResponse": "deleted — a route returns the domain models; @boundary_handler serializes them (jsonable_content)",
    "TaskFilterRequest": "deleted — no route bound it; the task list reads its filters from the query string",
    "TaskStatusUpdateRequest": "deleted — POST /api/{domain}/{uid}/status reads form['status'] (create_activity_field_api_routes)",
    "TaskAssignmentRequest": "deleted — TaskUpdateRequest.assignee assigns a task",
    # Request and view models no door bound, each with the live means that does its
    # job (docs/roadmap/request-models-no-door-reads.md § Retired). Registered: the ones
    # a doc taught; the rest were only ever named by that case file.
    "PauseHabitRequest": "deleted — POST /api/habits/{uid}/status with 'paused' (update_habit, status-guarded)",
    "ResumeHabitRequest": "deleted — POST /api/habits/{uid}/status with 'active'",
    "HabitCompletionRequest": "deleted — POST /api/habits/track binds TrackHabitRequest",
    "HabitCompletionCreateRequest": "deleted — POST /api/habits/track binds TrackHabitRequest",
    "SearchQueryRequest": "deleted — POST /api/search/unified binds SearchRequest (core/models/search_request.py)",
    "FacetSetRequest": "deleted — SearchRequest carries the facet fields",
    "UserPreferencesSchema": "deleted — POST /settings/save binds UserPreferencesFormRequest",
    "UserStatistics": "deleted — never computed; /api/analytics/productivity, /habit-consistency and /learning-velocity read the statistics",
    "UserServiceContext": "deleted — never built; UserContext is the one user context (core/services/user/unified_user_context.py)",
    "archive_habit": "deleted — a habit is archived through update_habit (status-guarded, streak-preservation rule), POST /api/habits/{uid}/status",
    "FilterRequestBase": "deleted — a filter request inherits RequestBase",
    "AnalyticsRequestBase": "deleted — an analytics request inherits RequestBase",
    "ListResponseBase": "deleted — a route returns the domain models; a non-entity envelope is a plain BaseModel (SearchResponse)",
    "ResponseBase": "deleted — a route returns the domain model; a non-entity envelope is a plain BaseModel (SearchResponse)",
    # The one audience vocabulary (ADR-088, Submit & Share arc PR 6a): the
    # create request carries ``audience`` (an ``AudienceSpec``); the raw
    # per-verb fields, the vault door's private parser and the pipeline's
    # absent-audience flag are gone.
    "share_with_users": "deleted — the create request's `audience` names a person as user:<username> (AudienceSpec, ADR-088)",
    "share_with_groups": "deleted — the create request's `audience` names a group as group:<uid> (AudienceSpec, ADR-088)",
    "submit_to_groups": "deleted — the create request's `audience` names a feedback target as teacher:<group_uid> / teachers (AudienceSpec, ADR-088)",
    "auto_share_to_exercise_groups": "deleted — `teachers` in the create request's `audience` is the exercise-groups feedback request (AudienceSpec, ADR-088)",
    "resolve_default_teachers": "deleted — the teachers expansion runs inside AudienceResolver.validate_references, before the first write",
    "shares_by_default": "deleted — an absent audience names nobody on every pipeline but teacher_review; there is no per-pipeline default flag",
    # Deleted modules
    "htmx_a11y": "module deleted — accessibility patterns moved inline",
    "sel_routes": "module deleted — SEL domain removed",
    "relationship_decorator": "deleted — use explicit delegation methods",
    "submissions_sharing_service": "replaced by UnifiedSharingService",
    "activity_review_service.py": "replaced by activity_report_service.py + review_queue_service.py",
    "planning_mixin.ActivityDataReader": "absorbed into UserContextBuilder",
    # Deleted public attributes
    "TasksService.analytics_engine": "removed — TaskKnowledgeAnalyzer now private in TasksIntelligenceService as self._knowledge_analyzer",
    "TasksService.ku_generation_service": "deleted — no Ku is generated from tasks; curriculum is authored in the content vault (ADR-091 S8)",
    # Deleted classes / concepts
    "ProfileLayout": "deleted — use BasePage(page_type=PageType.CUSTOM)",
    # The scheduled-report producer (retired 2026-09; calendar-priority-lens arc E3):
    # a report is minted by the request form or the detail page's Regenerate
    # (POST /activity-reports/for), never by a schedule.
    "ProgressReportWorker": "deleted — no scheduled report generation; reports are generated on request",
    "ProgressFeedbackWorker": "deleted — no scheduled report generation; reports are generated on request",
    "progress_report_worker": "deleted — no scheduled report generation; reports are generated on request",
    "progress_feedback_worker": "deleted — no scheduled report generation; reports are generated on request",
    "ProgressScheduleService": "deleted — no report schedules; reports are generated on request",
    "ProgressScheduleOperations": "deleted — no report schedules; reports are generated on request",
    "ReportScheduleBackend": "deleted — no ReportSchedule nodes",
    "ReportScheduleBackendOperations": "deleted — no ReportSchedule nodes",
    "ReportScheduleDTO": "deleted — no ReportSchedule nodes",
    "core.models.report_schedule": "deleted — no ReportSchedule nodes",
    "ScheduleCreateRequest": "deleted — no report schedules",
    "ScheduleUpdateRequest": "deleted — no report schedules",
    "MIN_AUTO_REPORT_INTERVAL_HOURS": "deleted — no scheduled report generation (MIN_REPORT_COOLDOWN_MINUTES is the on-demand cooldown)",
    "NeoLabel.REPORT_SCHEDULE": "deleted — no ReportSchedule nodes",
    "RelationshipName.HAS_SCHEDULE": "deleted — no ReportSchedule nodes",
    "PageType.HUB": "deleted — sidebar pages use PageType.CUSTOM + SidebarPage",
    "PageHead": "deleted — use build_head() from ui.layouts.base_page",
    # The route layer has two ownership doors (OWNERSHIP_VERIFICATION.md § Where
    # Verification Happens); a decorator form is not one of them.
    "with_ownership": "deleted — verify_entity_ownership (API) / require_owned_entity (UI)",
    "require_ownership_query": "deleted — verify_entity_ownership (API) / require_owned_entity (UI)",
    # A config-driven ownership-verified route is create_activity_{field,hierarchy,link}_api_routes
    # (a spec + a named ``apply`` adapter); a class factory resolving ``method_name`` strings is not.
    "OwnershipRouteFactory": (
        "deleted — verify_entity_ownership in the handler (API) / require_owned_entity (UI); "
        "config-driven shapes live on create_activity_*_api_routes"
    ),
    "OwnershipRoute": "deleted — see OwnershipRouteFactory",
    "OwnershipOperations": "deleted — OwnershipVerifier in core/ports/service_protocols.py",
    # MOC is emergent identity — any Entity with ORGANIZES edges; the ORGANIZES operations
    # are PsOrganizationService (PsService.organization) and the /api/path-steps/* routes.
    "MOCService": "deleted — MOC is emergent; ORGANIZES ops are PsOrganizationService (PsService.organization)",
    "MocNavigationService": "deleted — MOC is emergent; ORGANIZES ops are PsOrganizationService (PsService.organization)",
    # A submission's PathStep context rides the request: from_ps → UserEntryCreateRequest
    # .about_path_step_uid → UserEntryService._create_interaction_record(path_step_uid=…)
    # → Interaction.context_path_step_uid. No route helper resolves it.
    "_get_learning_context": (
        "deleted — the PathStep context is UserEntryCreateRequest.about_path_step_uid, "
        "carried into Interaction.context_path_step_uid by UserEntryService._create_interaction_record"
    ),
    # Finance is a Firefly III sidecar (ADR-052); SKUEL's own finance model is the invoice
    # (core/models/finance/invoice.py: InvoicePure / InvoiceDTO / InvoiceCreateRequest).
    "ExpensePure": "deleted — Finance is a Firefly III sidecar (ADR-052); the native model is InvoicePure",
    "ExpenseDTO": "deleted — Finance is a Firefly III sidecar (ADR-052); the native model is InvoiceDTO",
    "ExpenseCreateRequest": "deleted — Finance is a Firefly III sidecar (ADR-052); the native request is InvoiceCreateRequest",
    # The reconciler is the one directory-ingest door and VaultReconciler.preview the one
    # dry run (ADR-070 Decision 9, amended 2026-09-21); a raw ingest_directory over a
    # caller-chosen sub-directory reconciles nothing.
    "/api/ingest/vault": "deleted — POST /api/vault/sync/content (the reconciler) is the one directory door",
    "ingest_user_activities": "deleted — a per-user vault syncs through VaultReconciler (./dev vault-sync), never a raw ingest_directory script",
    "/api/ingest/domain": "deleted — POST /api/vault/sync/content (the reconciler) is the one directory door",
    "ingest_vault": "deleted — VaultReconciler.sync (./dev vault-sync) is the one directory ingest",
    "DryRunPreview": "deleted — VaultReconciler.preview (./dev vault-sync --preview) is the one dry run",
    "dry_run=True": "deleted from ingest_directory — VaultReconciler.preview is the one dry run",
    "check_existing_entities": "deleted — served only the ingest_directory dry-run mode",
    "IngestionResultsSummary": "deleted — the domain door's fragment; sync results render from VaultSyncStats",
    "DryRunPreviewComponent": "deleted — the domain door's fragment; the personal Preview sync renders VaultSyncPreview",
    # One ingestion system (ADR-070 Decision 9, amended 2026-09-22): the reconciler's routes
    # are the HTTP surface; no route takes a path; no manifest, no per-file door.
    "/api/ingest/file": "deleted — POST /api/vault/sync/content (the reconciler, smart mode) re-processes exactly the changed files",
    "/api/ingest/bundle": "deleted — no manifest format; the reconciler's two-phase walk needs no import order",
    "ingest_bundle": "deleted — VaultReconciler.sync (./dev vault-sync) is the one ingestion; no manifest format",
    "BundleStats": "deleted — the reconciler reports VaultSyncStats",
    "find_entity_file": "deleted — served only ingest_bundle",
    "_validate_ingestion_path": "deleted — no HTTP route takes a path to ingest; the reconciler walks VaultRegistry roots",
    "_resolve_allowed_ingestion_roots": "deleted — no HTTP route takes a path to ingest; the reconciler walks VaultRegistry roots",
    "SKUEL_INGESTION_ALLOWED_PATHS": "deleted — no HTTP route takes a path to ingest; vault roots are INGESTION_PATH / VAULT_ROOT / SKUEL_USER_VAULTS_ROOT",
    "ingest_nous": "deleted — content is ingested by the reconciler (./dev vault-sync), never a per-folder script",
    "generate_kus_from_moc": "deleted — `moc: true` frontmatter is the ORGANIZES authoring surface (UNIFIED_INGESTION_GUIDE § MOC files)",
    "hierarchy_parser": "deleted — served only generate_kus_from_moc",
    # Sharing (docs/roadmap/sharing-http-door.md): the shareable rule is
    # _check_shareable, applied inside every mutation; the two live group readers
    # (the groups hub per group on SHARED_WITH_GROUP, the review queue on
    # SUBMITTED_TO_GROUP — ADR-088 §2) cover both consumer shapes, so there is no
    # cross-group aggregate.
    "verify_shareable": "deleted — the rule is applied inside share / set_visibility / share_with_group; no standalone pre-flight",
    "query_shareable_status": "deleted — served only verify_shareable",
    "get_shared_with_me_via_groups": "deleted — get_shared_with_me (the Shared-with-you union, gated by build_audience_fragment; narrowed by via for the groups hub) / get_review_queue (owners, SUBMITTED_TO_GROUP) are the two group readers",
    "query_shared_with_me_via_groups": "deleted — served only get_shared_with_me_via_groups",
    # The access list is Your wall (ADR-088 §6, Submit & Share arc PR 6b): one query,
    # get_shared_by_me, lists every owned entry with its people and groups and narrows
    # to one entry for the Share panel — never a per-entity access-list query beside it.
    # Keyed with the call paren: underscore adjacency would otherwise match the live
    # get_shared_with_me / the wall's get_shared_by_me.
    "get_shared_with(": "deleted — the owner's access list is get_shared_by_me (Your wall); no per-entity listing",
    "query_shared_with_users": "deleted — served only get_shared_with; query_shared_by_me is the wall's read",
    "get_groups_shared_with": "deleted — the wall's groups column (get_shared_by_me) is the group access list",
    "query_groups_shared_with": "deleted — served only get_groups_shared_with",
    "get_user_entries_shared_with_group": "deleted — the groups hub reads get_shared_with_me(via=group_uid), the one Shared-with-you reader gated by build_audience_fragment",
    "query_user_entries_shared_with_group": "deleted — served only get_user_entries_shared_with_group",
    "get_shares_granted": "deleted — the privacy summary's shares_granted is the wall's read (get_shared_by_me), never a second access list",
    "create_student_share": "deleted — no report writer creates a student self-share (R3: feedback lives in the GradeBook); the student reads the report as its owner",
    # The recipient read (ADR-088 §3, §5): a UserEntry opens at /gradebook/{uid} for
    # whoever the share links name — one audience read, one detail page, never a
    # second per-group read or a peer page beside it.
    "get_user_entry_shared_with_group": "deleted — /gradebook/{uid} opens for the owner or a recipient through get_visible_to_user (read_visibility OWNER_OR_AUDIENCE, ADR-088 §5); no per-group peer read",
    "query_user_entry_shared_with_group": "deleted — served only get_user_entry_shared_with_group; the audience predicate is build_audience_fragment, composed by build_search_visibility_clause",
    "/groups/{group_uid}/entries/{entry_uid}": "deleted — a listed entry opens at /gradebook/{entry_uid}, which renders the recipient card for a viewer who is not the owner (R6)",
    "PeerEntryView": "deleted — ui/gradebook/recipient_card.py RecipientEntryCard is the one recipient view (title, description, from, date, badge, file link — never status or the processed body)",
    "PeerEntryNotFound": "deleted — /gradebook/{uid} refuses a non-recipient through refuse() at a real 404",
    # The Submit page (Submit & Share arc PR 7): one route, /submissions/submit. The two
    # deleted routes (/submissions/exercise, the legacy /submit 302) have no row here — a
    # route string is route_claims' to report (a bare claim on either is fiction now that
    # no handler serves it), and as keys both over-match: /submit prefixes five live routes
    # (/submit/journals/…, /login/submit, …) and /submissions/exercise sits inside the
    # historical model path core/models/submissions/exercise_submission.py.
    "submissions_exercise_page": "deleted — submissions_submit_page serves /submissions/submit",
    "submit_redirect": "deleted — /submit is gone, not redirected (One Path Forward); every link points at /submissions/submit",
    # Vault notes are drafts (Submit & Share arc PR 8, R9): a note is never shared, its
    # frozen copy records its provenance first-class and is deduplicated on a fingerprint.
    "get_latest_entry_for_exercise": "deleted — a vault note's copies are deduplicated by provenance: get_latest_copy_of_note (the newest copy's submission_fingerprint), never an exercise lineage",
    "submitted_from_entry": "deleted — a frozen copy's provenance is the first-class submitted_from_uid property, never a metadata key",
    "ShareOutcome.withheld": "deleted — a living vault note is a draft and names no audience at all (create_entry refuses one on a caller uid); nothing is withheld",
    "retract_defaulted_vault_note_shares": "deleted — a vault note is never shared (R9); scripts/migrations/vault_notes_are_drafts_2026_09.py retracts any share link a living note holds",
    # The EntryReport access check (ADR-088 §3): a link grants what its reader reads,
    # and a report is an owner read — no standalone check.
    "check_access": "deleted — no standalone access check; an EntryReport is an owner read (EntryReportService.get_for_user, the OWNER_ONLY clause of ADR-085's chokepoint), every other read composes its audience from build_search_visibility_clause",
    "query_access": "deleted — served only check_access",
    "check_report_access": "deleted — the orchestrator's caller-less wrapper over check_access; get_entry_report_view is the owner read",
    # The report page reaches the revision sent with a report through its RESPONDS_TO_REPORT
    # edge, inside the report's owner read — never by matching every revision's report_uid.
    "get_by_report_uid": "deleted — a scan of every revision (no index on report_uid); the report's owner read (EntryReportBackend.get_for_owner) carries the revision through its RESPONDS_TO_REPORT edge",
    "get_revision_by_report": "deleted — a caller-less orchestrator wrapper over get_by_report_uid",
    # visibility is public-or-not (ADR-088 §4): the share links are the one record of
    # who else may open an entity, and no in-memory check reads the property.
    "Visibility.SHARED": "deleted — the share links (SHARES_WITH, SHARED_WITH_GROUP) are the one record of a share; the property is public-or-not",
    "Visibility.TEAM": "deleted — a reserved value nothing read; group audience is the SHARED_WITH_GROUP edge",
    "is_restricted": "deleted — served only the three-level ladder; PUBLIC is the one published state (Visibility.is_public)",
    "can_view": "deleted — Entity / UserOwnedEntity in-memory access check with zero callers; every read composes its audience in Cypher through build_search_visibility_clause (ADR-085)",
    "EntityUpdateRequest": "deleted — never wired; every domain has its own *UpdateRequest (TaskUpdateRequest, FormTemplateUpdateRequest, …)",
    "EntityResponse": "deleted — never wired; routes render FT or return the domain's own response shape",
    "EntityListResponse": "deleted — served only EntityResponse",
    "EventResponse": "deleted — never wired; the Events API renders through the CRUD factory, not a response model",
    "EventListResponse": "deleted — served only EventResponse",
    # Deleted enum members
    # A step names Activities at the template grain only (ADR-091 § S2): no edge runs from a
    # step to an Activity. The rich-context keys practice_habits / practice_tasks are live —
    # they read the learner's own Activities stamped with the step.
    "BUILDS_HABIT": (
        "deleted — a step names a habit template: (PathStep)-[:HAS_HABIT_TEMPLATE]->(HabitTemplate); "
        "the learner's own habit from it carries source_path_step_uid (ADR-091 § S2)"
    ),
    "ASSIGNS_TASK": (
        "deleted — a step names a task template: (PathStep)-[:HAS_TASK_TEMPLATE]->(TaskTemplate); "
        "the learner's own task from it carries source_path_step_uid (ADR-091 § S2)"
    ),
    "GUIDED_BY_PRINCIPLE": (
        "deleted — a step names a principle template: (PathStep)-[:HAS_PRINCIPLE_TEMPLATE]->"
        "(PrincipleTemplate); a principle supports a goal through SUPPORTS_GOAL (ADR-090, ADR-091 § S2)"
    ),
    # A principle ↔ goal link is one edge, written and read as SUPPORTS_GOAL from the
    # principle (ADR-090).
    "GUIDES_GOAL": (
        "deleted — a principle supports a goal: (Principle)-[:SUPPORTS_GOAL]->(Goal), "
        "read as the principle's supported_goals and the goal's supporting_principles (ADR-090)"
    ),
    # A principle ↔ choice link is one edge, INFORMS_CHOICE from the principle (ADR-090);
    # both former types retired whole.
    "GUIDES_CHOICE": (
        "deleted — a principle informs a choice: (Principle)-[:INFORMS_CHOICE]->(Choice), "
        "read as the principle's informed_choices and the choice's informing_principles (ADR-090)"
    ),
    "INFORMED_BY_PRINCIPLE": (
        "deleted — a principle informs a choice: (Principle)-[:INFORMS_CHOICE]->(Choice), "
        "read as the choice's informing_principles and the principle's informed_choices (ADR-090)"
    ),
    # A task ↔ goal link is one edge, CONTRIBUTES_TO_GOAL from the task — the edge events
    # use (ADR-090). Task.fulfills_goal_uid went with the type; Goal.fulfills_goal_uid (a
    # sub-goal's parent) is a different, live field, so the field name has no entry here.
    "FULFILLS_GOAL": (
        "deleted — a task contributes to a goal: (Task)-[:CONTRIBUTES_TO_GOAL]->(Goal), "
        "read as the task's contributing_goals and the goal's contributing_tasks (ADR-090)"
    ),
    # An event ↔ principle link is one edge, DEMONSTRATES_PRINCIPLE from the event; an
    # event that reinforces a habit is REINFORCES_HABIT (ADR-090). The event's
    # practiced_habits view and user-context key name the same link.
    "PRACTICED_AT_EVENT": (
        "deleted — an event demonstrates a principle: (Event)-[:DEMONSTRATES_PRINCIPLE]->(Principle), "
        "read as the event's demonstrated_principles and the principle's demonstrating_events; "
        "an event reinforcing a habit is (Event)-[:REINFORCES_HABIT]->(Habit) (ADR-090)"
    ),
    "practiced_habits": (
        "retired — an event's habits are the ones it reinforces, (Event)-[:REINFORCES_HABIT]->(Habit), "
        "read as the event's reinforced_habits and the habit's reinforcing_events (ADR-090)"
    ),
    "Pipeline.JOURNAL": (
        "deleted — where a journal goes is stated in the Pipeline class docstring "
        "(core/models/enums/pipeline.py, after the Values block)"
    ),
    # The teacher's exercise list is the mapped owner read (ExerciseService.list_user_exercises).
    "get_user_exercises": "deleted — an exercise has no owner, so there is no owner list (ADR-091 S4)",
    # Keyed with the call paren: underscore adjacency would otherwise match the live
    # get_student_exercises_with_status.
    "get_student_exercises(": "deleted — a student's exercise lists are get_student_exercises_with_status / get_enrolled_ps_exercises_with_status",
    # The teacher review body reads one status constant and renders one action rule.
    "NEEDS_REVIEW_STATUSES": "deleted — the review actions read REVIEWABLE_ENTRY_STATUSES (core/models/enums/entity_enums.py), the writers' own guard set",
    "render_student_detail_tabs": "deleted — the per-student page renders render_student_detail_sections",
    "PageLayout": "deleted — use BasePage",
    "SimplePageLayout": "deleted — use BasePage",
    "DrawerLayout": "deleted — use SidebarPage from ui.patterns.sidebar",
    "create_drawer_layout": "deleted — use SidebarPage from ui.patterns.sidebar",
    # Deleted directories referenced as import paths
    # (core/models/ku/ is a LIVE package — ku.py. Only the old ku_enums
    #  module is gone; the RENAMED "from core.models.ku.ku_enums import" rule covers it.)
    "components.tasks": "components/ deleted — use ui.tasks.views",
    "components.goals": "components/ deleted — use ui.goals.views",
    "components.habits": "components/ deleted — use ui.habits.views",
    "components.events": "components/ deleted — use ui.events.views",
    # Curriculum is authored in the content vault (ADR-091 S8): no Ku is generated
    # from task patterns, and the generated `ku_{slug}_{random}` uid form is retired.
    "InsightGenerationService": "deleted — no Ku is generated from tasks; curriculum is authored in the content vault (ADR-091 S8)",
    "ku_generation_service": "deleted — no Ku is generated from tasks; curriculum is authored in the content vault (ADR-091 S8)",
    "trigger_manual_knowledge_generation": "deleted — no Ku is generated from tasks (ADR-091 S8)",
    "_trigger_knowledge_generation": "deleted — no Ku is generated from tasks (ADR-091 S8)",
    "generate_knowledge_uid": "deleted — a Ku uid is authored in the vault as ku.{ns}.{slug} (ADR-013, amended 2026-10-16)",
    "components.choices": "components/ deleted — use ui.choices.views",
    "components.principles": "components/ deleted — use ui.principles.views",
    # A request reached without a session is refused, never served as a default user.
    "get_current_user_or_default": "deleted — require_authenticated_user (a user is required) or get_current_user (UserUID | None)",
    "optional_auth": "deleted — read get_current_user(request), which is None with no session",
    "DEFAULT_DEV_USER": "deleted — no request is served as a default user",
    # A user uid is generated; nothing mints one from a name (uid arc residuals, 2026-10-24).
    "normalize_user_uid": "deleted — a user uid is generated (user_{16 hex}), never derived from a name",
    # Entity kind is read from the node's labels, never its uid (ADR-013 never-sniff).
    "_extract_label_from_uid": "deleted — relationship validation reads the source label from the node (_pick_domain_label)",
    # Transcript formatting instructions are a prompt-registry template, not graph nodes.
    "instruction_set_uid": "deleted — the formatting instructions are the transcript_formatting prompt template",
    "create_instruction_set": "deleted — override the transcript_formatting template at data/instructions/transcript_formatting.md",
    "list_instruction_sets": "deleted — the formatting instructions are the transcript_formatting prompt template",
    "load_exercise_instructions": "deleted — the formatting instructions are the transcript_formatting prompt template",
    # A learner's counts are read from their edges; the user node holds no copy of them.
    "update_user_progress": "deleted — concepts mastered are MASTERED edges, a completed path is its ENROLLED_IN edge's status",
    "_update_progress_metrics": "deleted — concepts mastered are counted from MASTERED edges (UserProgressBackend.get_mastered_knowledge)",
    "_update_path_completion_progress": "deleted — a completed path is its ENROLLED_IN edge's status (get_completed_learning_paths)",
    # A learner's current goals are the goals they own with an active status.
    "get_current_goals": "deleted — read the learner's owned goals (:OWNS) by status",
    "has_active_goals": "deleted — read the learner's owned goals (:OWNS) by status",
    # Each domain owns its progress write; no entity model has a `progress` property.
    # Call-shaped: the live pathways handler is `update_progress_route`.
    "update_progress(": "deleted — goals: update_goal_progress; mastery: MASTERED edges; tasks and habits: their completion doors",
    "ProgressResult": "deleted — nothing returned it; each progress door returns its own entity",
    # A goal carries its milestones: the goal page and the goal's JSON read them from it.
    "get_goal_milestones": "deleted — read Goal.milestones (the goal's JSON carries each milestone with its uid)",
    # An update is a *UpdateIntent or a RawChanges patch; no TypedDict spells one.
    "BaseUpdatePayload": "deleted — an update is a *UpdateIntent or a RawChanges patch (core/models/update_contracts.py)",
    "KuUpdatePayload": "deleted — curriculum has no update door: the content-vault sync is its one writer (ADR-091)",
    "PsUpdatePayload": "deleted — curriculum has no update door: the content-vault sync is its one writer (ADR-091)",
    "LpUpdatePayload": "deleted — curriculum has no update door: the content-vault sync is its one writer (ADR-091)",
    "FinanceUpdatePayload": "deleted — expenses live in Firefly III (ADR-052); SKUEL holds no expense entity",
    "ReportUpdatePayload": "deleted — a UserEntry's processing state is written by UserEntryService.update_processed_content / update_processing_state",
    # A filter is FilterParams, keyed by the fields of the model being read.
    "BaseFilterSpec": "deleted — a filter is FilterParams (core/models/type_hints.py), keyed by the model's fields",
    "ActivityFilterSpec": "deleted — a filter is FilterParams (core/models/type_hints.py), keyed by the model's fields",
    "CurriculumFilterSpec": "deleted — a filter is FilterParams; curriculum's edge filters are the SearchRequest relationship flags",
    "PrinciplesFilterSpec": "deleted — a filter is FilterParams (core/models/type_hints.py), keyed by the model's fields",
    "PropertyFilterSpec": "deleted — find_by takes the operator suffix on a model field (strength__gte=0.8)",
    # An update is a patch of the fields it changes, never a model written back whole.
    # Matches update_from_dict too: the boundary admits an underscore neighbour.
    "update_from": "deleted, with update_from_dict — an update is a *UpdateIntent or a RawChanges patch of the fields it changes (ADR-066)",
    # A stored thing's one model is its frozen dataclass, and the Neo4j mapper is the one reader
    # and writer between it and a node (ADR-092). `dto_class` also matches `_dto_class`
    # (underscore neighbour).
    "dto_class": "deleted, with _dto_class — DomainConfig names model_class alone (ADR-092)",
    "ConversionHelpersMixin": "deleted — BaseService has five mixins; a backend answers the models the mapper builds (ADR-092)",
    "conversion_helpers_mixin": "deleted — BaseService has five mixins; a backend answers the models the mapper builds (ADR-092)",
    "ConversionOperations": "deleted — a backend answers the models the mapper builds (ADR-092)",
    "DTOProtocol": "deleted — a stored thing's one model is its frozen dataclass (ADR-092)",
    "DomainModelClassProtocol": "deleted — DomainConfig.model_class names the model (ADR-092)",
    "_ensure_configured_for_search": "deleted — the search reads answer the backend's models; no DTO class is checked (ADR-092)",
    "_ensure_conversion_classes": "deleted — a backend answers the models the mapper builds (ADR-092)",
    # An entity's one model is its Entity class: no DTO and no converter stand between it and
    # its node.
    "EntityDTO": "deleted — Entity is the one model; the mapper reads and writes it (ADR-092)",
    "UserOwnedDTO": "deleted — UserOwnedEntity is the one model (ADR-092)",
    "CurriculumDTO": "deleted — Curriculum is the one model (ADR-092)",
    "ChoiceDTO": "deleted — Choice is the one model; the mapper reads and writes it (ADR-092)",
    "EventDTO": "deleted — Event is the one model; the mapper reads and writes it (ADR-092)",
    "ExerciseDTO": "deleted — Exercise is the one model; the mapper reads and writes it (ADR-092)",
    "RevisedExerciseDTO": "deleted — RevisedExercise is the one model; the mapper reads and writes it (ADR-092)",
    "FormSubmissionDTO": "deleted — FormSubmission is the one model; the mapper reads and writes it (ADR-092)",
    "FormTemplateDTO": "deleted — FormTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "GoalDTO": "deleted — Goal is the one model; the mapper reads and writes it (ADR-092)",
    "HabitDTO": "deleted — Habit is the one model; the mapper reads and writes it (ADR-092)",
    "InteractionDTO": "deleted — Interaction is the one model; the mapper reads and writes it (ADR-092)",
    "KuDTO": "deleted — Ku is the one model; the mapper reads and writes it (ADR-092)",
    "LifePathDTO": "deleted — LifePath is the one model; the mapper reads and writes it (ADR-092)",
    "LearningPathDTO": "deleted — LearningPath is the one model; the mapper reads and writes it (ADR-092)",
    "PathStepDTO": "deleted — PathStep is the one model; the mapper reads and writes it (ADR-092)",
    "PrincipleDTO": "deleted — Principle is the one model; the mapper reads and writes it (ADR-092)",
    "ActivityReportDTO": "deleted — ActivityReport is the one model; the mapper reads and writes it (ADR-092)",
    "EntryReportDTO": "deleted — EntryReport is the one model; the mapper reads and writes it (ADR-092)",
    "ResourceDTO": "deleted — Resource is the one model; the mapper reads and writes it (ADR-092)",
    "TaskDTO": "deleted — Task is the one model; the mapper reads and writes it (ADR-092)",
    "ChoiceTemplateDTO": "deleted — ChoiceTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "EventTemplateDTO": "deleted — EventTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "GoalTemplateDTO": "deleted — GoalTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "HabitTemplateDTO": "deleted — HabitTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "PrincipleTemplateDTO": "deleted — PrincipleTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "TaskTemplateDTO": "deleted — TaskTemplate is the one model; the mapper reads and writes it (ADR-092)",
    "UserEntryDTO": "deleted — UserEntry is the one model; the mapper reads and writes it (ADR-092)",
    "KnowledgeUnitDTO": "deleted — Ku is the one model (ADR-092)",
    "GroupDTO": "deleted — Group is the one model, outside Entity (ADR-092 D6)",
    "group_pure_to_dto": "deleted — the mapper writes a Group (ADR-092)",
    "group_dto_to_pure": "deleted — the mapper reads a Group (ADR-092)",
    "conversion_protocols": "deleted — no DTO conversion is declared: a model is read and written by the mapper (ADR-092)",
    "DTOConvertible": "deleted — no DTO conversion is declared (ADR-092)",
    "DomainModelConvertible": "deleted — no DTO conversion is declared (ADR-092)",
    "_from_dto": "deleted — the mapper builds a model from a node (from_neo4j_node) (ADR-092)",
    "Entity.from_dto": "deleted — the mapper builds a model from a node (from_neo4j_node) (ADR-092)",
    "from_interaction_dto": "deleted — the mapper builds an Interaction (ADR-092)",
    "jsonable_to_offset": "deleted — the mapper reads a stored RelativeOffset as the dataclass (ADR-092); authored_offset_to_jsonable reads a vault file's offset",
    # A letter beside a name blocks a match, so each plural is a name of its own.
    "parse_time_field": "deleted — the mapper reads a field by its declared type (ADR-092)",
    "parse_time_fields": "deleted — the mapper reads each field by its declared type (ADR-092)",
    "ensure_list_field": "deleted — the mapper reads a field by its declared type (ADR-092)",
    "ensure_list_fields": "deleted — the mapper reads each field by its declared type (ADR-092)",
    "read_json_text": "deleted — the mapper decodes a JSON-text field by its declared type (ADR-092)",
    "convert_dates_to_iso": "deleted — the mapper's writers store a date by its field's type (ADR-092)",
    "convert_datetimes_to_iso": "deleted — the mapper's writers store an instant by its field's type (ADR-092)",
    # A stored thing outside Entity (User, Group, Askesis and the rest) has one model too, and
    # the mapper reads each field of it by its declared type (ADR-092 D6).
    "UserDTO": "deleted — User is the one model; the mapper reads and writes it (ADR-092 D6)",
    "UserPreferencesDTO": "deleted — UserPreferences is the one model; the mapper reads and writes it (ADR-092 D6)",
    "PrincipleReflectionDTO": "deleted — PrincipleReflection is the one model; the mapper reads and writes it (ADR-092 D6)",
    "AskesisDTO": "deleted — Askesis is the one model; the mapper reads and writes it (ADR-092 D6)",
    "HabitCompletionDTO": "deleted — HabitCompletion is the one model; the mapper reads and writes it (ADR-092 D6)",
    "AnalyticsSummaryDTO": "deleted — AnalyticsSummary is the one model; AnalyticsService builds it, and nothing stores it (ADR-092)",
    "AskesisCreateDTO": "deleted — the request builds the Askesis model (ADR-092 D4)",
    "AskesisUpdateDTO": "deleted — an Askesis update is a patch of the fields it changes (ADR-092 D4)",
    "SearchResultDTO": "deleted — the search hub answers models (ADR-092)",
    "dto_helpers": "deleted — the mapper is the one reader and writer (ADR-092)",
    "askesis_converters": "deleted — the mapper reads and writes Askesis (ADR-092 D6)",
    "search_models": "deleted — the search hub answers models (ADR-092)",
    "domain_to_dto": "deleted — the mapper writes a model (to_neo4j_node) (ADR-092)",
    "dto_from_dict": "deleted — the mapper builds a model from a node (from_neo4j_node) (ADR-092)",
    "dto_to_dict": "deleted — the mapper writes a model (to_neo4j_node) (ADR-092)",
    "dict_from_dto": "deleted — the mapper writes a model (to_neo4j_node) (ADR-092)",
    "parse_enum_field": "deleted — the mapper reads an enum field by its annotation (ADR-092)",
    "parse_date_field": "deleted — the mapper reads a date by its field's type (ADR-092)",
    "parse_date_fields": "deleted — the mapper reads each date by its field's type (ADR-092)",
    "parse_datetime_field": "deleted — the mapper reads an instant by its field's type (ADR-092)",
    "parse_datetime_fields": "deleted — the mapper reads each instant by its field's type (ADR-092)",
    "ensure_dict_field": "deleted — the mapper reads a field by its declared type (ADR-092)",
    "ensure_dict_fields": "deleted — the mapper reads each field by its declared type (ADR-092)",
    "convert_enums_to_values": "deleted — the mapper's writers store an enum as its member's value (ADR-092)",
    "enum_fields_for": "deleted — a model annotates an enum field with its enum, and the mapper reads it so (ADR-092)",
    "dto_to_summary": "deleted — AnalyticsService builds AnalyticsSummary itself (ADR-092)",
    "summary_to_dto": "deleted — AnalyticsSummary is the one model; nothing converts it (ADR-092)",
    "askesis_create_request_to_dto": "deleted — the request builds the Askesis model (ADR-092 D4)",
    "askesis_update_request_to_dto": "deleted — an Askesis update is a patch of the fields it changes (ADR-092 D4)",
    "create_askesis_dto_from_create_dto": "deleted — the request builds the Askesis model (ADR-092 D4)",
    "askesis_update_changes": "deleted — an Askesis update is a patch of the fields it changes (ADR-092 D4)",
    "dto_converters": "deleted — the rich context holds models the mapper builds (ADR-092)",
    # core/ never receives a node's property map: a backend read answers a model or a typed
    # row (ADR-092 D3).
    "get_batch_cross_domain_context": "deleted — the cross-domain reads answer models and typed rows (ADR-092 D3)",
    "HierarchyContextRaw": "deleted — the hierarchy read answers typed rows (ADR-092 D3)",
    "get_hierarchy_raw": "deleted — the hierarchy read answers typed rows (ADR-092 D3)",
    "_insight_from_node": "deleted — the insight backend's _insight builds each PersistedInsight with its from_dict, below the boundary (ADR-092 D3)",
    "include_properties": "deleted — traverse answers typed rows, with no property-map option (ADR-092 D3)",
    "read_entity_fields": "deleted — the vault door's post-write read answers typed rows (read_post_write_rows)",
    "EVENT_SOURCE_FIELDS": "deleted — the post-write row declares the fields an event reads (read_post_write_rows)",
    "REOPEN_EVENT_SOURCE_FIELDS": "deleted — the post-write row declares the fields an event reads (read_post_write_rows)",
    "_to_native": "deleted — the post-write row is read by the mapper's per-field rule (ADR-092 D3)",
    "_as_date": "deleted — the post-write row is read by the mapper's per-field rule (ADR-092 D3)",
    "_as_datetime": "deleted — the post-write row is read by the mapper's per-field rule (ADR-092 D3)",
    "_is_working_status": "deleted — the post-write row carries the status as its enum (ADR-092 D3)",
    "_stamp_of": "deleted — the post-write row is read by the mapper's per-field rule (ADR-092 D3)",
    "_rows_with_submitter": "deleted — get_submissions_for_template answers a typed row: the model and its owner",
    "get_submissions_for_template_for_teacher": "never existed — the method is get_submissions_for_template",
    "get_dict_score": "deleted — a search hit carries its score (IndexHit, HybridSearchHit)",
    "get_entity_type_value": "deleted — a search hit carries its model, whose entity_type is an EntityType",
    "_match_reason": "deleted — the search rows are typed (IndexHit, HybridSearchHit, FacetedRecord)",
}


def _boundary_pattern(key: str) -> re.Pattern[str]:
    """Compile a key with boundaries that block alphanumeric neighbors only.

    Prevents `PageHead` matching inside `PageHeader`, while underscore
    adjacency still matches so deleted snake_case names are caught inside
    derived symbols (`sel_routes` in `create_sel_routes`). Keys ending in a
    non-word character (`core.models.ku.`) keep prefix-matching.
    """
    prefix = r"(?<![A-Za-z0-9])" if key[0].isalnum() or key[0] == "_" else ""
    suffix = r"(?![A-Za-z0-9])" if key[-1].isalnum() or key[-1] == "_" else ""
    return re.compile(prefix + re.escape(key) + suffix)


_RENAMED_PATTERNS = {old: _boundary_pattern(old) for old in RENAMED}
_DELETED_PATTERNS = {old: _boundary_pattern(old) for old in DELETED}


# The scanner's own documentation necessarily names tracked identifiers as
# examples (sample output, the "What's tracked" table) — skip it to avoid
# permanent self-flagging noise.
#
# SKIP_FILES is a WHOLE-FILE blind spot and must stay narrow: exactly the one
# doc whose subject is the scanner itself. Its blast radius is audited by
# tests/unit/scripts/test_stale_names_suppression.py — every hidden hit must sit
# under a heading that documents the scanner. Do NOT add maintained docs here to
# force the count down; that is the "no suppressions to hit a number" anti-pattern
# (reverted in PR #986). Use ALLOWED_OCCURRENCES (below) for an intentional
# identifier in an otherwise-scanned doc.
#
# No directory-scope exclusion. An earlier cut excluded docs/migrations/ wholesale
# as a "frozen archive", but that premise is false: several migration guides are
# maintained and current-facing (NEO4J_GENAI_MIGRATION.md updates its class names to
# current; DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md was refreshed by an Aug-2026
# census, and rename campaigns like #867 sweep the subtree). A whole-subtree exclusion
# would blind a genuine rename in those, and its audit — "some hit somewhere in the
# tree" — could not tell (Codex, PR #988). Frozen before/after snippets inside those
# guides get occurrence-level allowances instead, each individually audited.
SKIP_FILES = {
    ROOT / "docs" / "tools" / "HEALTH_CHECKS.md",
}


class Allow(NamedTuple):
    """One audited intentional-mention grant: a rationale and how many hits it covers.

    ``hits`` is how many raw hits the anchored (line, identifier) legitimately has —
    almost always 1, but >1 when a single physical line names the identifier more than
    once (e.g. two inline-code spans). The scanner suppresses only ``hits`` of them at the
    anchor and reports any surplus, and the audit pins ``hits`` to the real number — so a
    newly-added same-line occurrence is both reported by the scanner AND fails the audit,
    instead of riding along under the grant (Codex, PR #988). Not named ``count``: that
    field would shadow the inherited ``tuple.count`` method.
    """

    why: str
    hits: int = 1


# ── Occurrence-level allowlist (audited, line-anchored, count-pinned) ─────────
# {relative_path: {(line_number, old_identifier): Allow(why, hits=1)}} — exempts a
# fixed number of hits at ONE line in one maintained doc. Every other line, every other
# identifier, and any hit beyond ``hits`` on the same line stays scanned. This is the
# surgical alternative to SKIP_FILES: it does not blind the whole file, and — because it
# anchors on the LINE and pins the COUNT — a genuinely-stale mention of an already-allowed
# identifier is still reported whether it lands on a different line or as an extra hit on
# the same line (Codex, PR #988: a bare (file, identifier) key would suppress both
# silently and the audit would stay green). ``line_number`` is the 1-based file line as
# this scanner reports it (run with --verbose to read it off).
#
# Use it for a doc that is otherwise current but MUST name a retired identifier at a
# specific place — an ADR's before/after table, TROUBLESHOOTING's verbatim
# import-error strings users search for, a doc that demonstrates this scanner, or a
# frozen before/after snippet inside a still-maintained migration guide.
#
# Every entry is audited (tests/unit/scripts/test_stale_names_allowed_occurrences.py):
# the file must be a live scan target, each (line, identifier) must raw-match at that
# exact line EXACTLY ``hits`` times (a moved line, wrong count, or dead entry is a
# finding, SKUEL026-style — and forces the anchor to be re-verified), and each must
# carry a rationale.
#
# Per-file rationales (shared by every entry in that file — the reason a given doc names
# retired identifiers is uniform within it: a changelog, a before/after table, a frozen
# migration record). Each was verified per-example against the doc, 2026-08 (#983).
_adr028 = "ADR-028 'Gone since' record -- names the KuType member the MOC service was deleted with"
_adr028_phases = (
    "ADR-028's Phases 3-4 record names KuGraphService as decided then -- the service has since gone"
)
_adr060 = "ADR-060 consequences record lists the signatures that decision touched -- those methods have since gone"
_adr040 = "decision Context + struck-through withdrawn processor_type clause + amendment naming the retired ProcessorType (self-notes the scanner flags it)"
_adr041 = (
    "ADR-041 before/after record of the KuType/KuStatus -> EntityType/EntityStatus unification"
)
_adr042 = "ADR-042 records sharing extracted from SubmissionsSharingService into UnifiedSharingService -- the before-state"
_adr043 = (
    "decision-time bootstrap gating snapshot -- all three named services have since been renamed"
)
_adr054 = "ADR-054 before/after record of the ProcessorType/EXERCISE_SUBMISSION/JE_* -> UserEntry collapse"
_ux_arc2 = "feedback-loop UX arc 2 record (done/) naming the action-form status set PR A of the arc-close pre-flight replaced"
_review_sync = "SYNC_UNIFICATION_REVIEW finding A3 (2026-07-01) names the bundle route it reviewed -- a dated review record of commit 638d2fa, superseded by ADR-070 Decision 9's 2026-09-22 amendment"
_adr014 = "ADR-014 changelog row recording the bundle mechanism and /api/ingest/* doors deleted for one ingestion system -- the record names what it retired"
_adr070 = "ADR-070 Decision 9 amendments (2026-09-21, 2026-09-22) + changelog rows recording the raw ingest doors, the dry-run mode, the bundle mechanism, the HTTP path allowlist and the nous generator pair deleted with them -- the decision names what it retired"
_adr066 = "ADR-066's 2026-11-21 amendment withdrawing path #3 names the in-place DTO update deleted with it -- the decision names what it retired"
_adr073 = "ADR-073 § 3 amendment (2026-09-02) recording the Pipeline.JOURNAL deletion -- the decision names what it retired"
_defiction = "the docs de-fiction arc's record names every route, symbol and decorator its sweeps retired -- a finding list is unreadable without the name it found"
_symbol_queue = "the symbol-claim queue's verdict table teaches 'fictional namespace, real members' by naming its two worked instances -- the verdict is unintelligible without them"
_adr083 = "ADR-083 § 5's shipped-with record names the constant the LLM factory default was aligned to, and what it is called now"
_adr088_2b = "the retired EntryReport access check named where it stood -- ADR-038/042/054 sketches and the position-2 migration record are frozen decision text; ADR-088 §3 is the record that retired it"
_adr088_2a = "the retired visibility ladder named where it stood -- ADR-038's Data Model record and ADR-040's Context inventory are frozen decision text; ADR-088 §4 is the record that collapsed the enum"
_adr088_6a = "the retired create-request audience fields named where they stood -- ADR-054 §5's submit-time gate is frozen decision text; the PR 6a note above it names the one vocabulary that replaced them"
_adr088_6b = "ADR-088 PR 6b -- the access list is Your wall (get_shared_by_me); the per-entity listings and the per-group reader are deleted, and the record names what it added"
_sharing_door = "the sharing-door record -- ADR-038's amendment, the deferred-work MOC line and the case file's per-method table name the two methods (and their backend twins) that no longer exist"
_review_gate_name = "the arc's record of the review-write gate's narrowing names the gate by the name it carried then -- a closed record of what was built, read against the rename it predates"
_askesis_arch = "change-history table recording the entities_rich unification / ActivityDataReader absorption / ActivityReviewService split"
_askesis_intel = "'the former ActivityReviewService was split' -- historical record of the split"
_entity_arch = "'Pipeline and ReportSource (supersede ProcessorType)' explainer -- names the retired enum to document its replacement"
_m2a = "'Methods moved from' provenance table -- names the source file the methods migrated from"
_m_actui = "migration record -- test snippets using KuStatus as it stood pre-EntityStatus rename"
_m_assign = "migration record -- __all__ export snapshot naming ProcessorType"
_m_backends = "migration record -- 'Files Modified'/'Why it stays' tables naming the pre-migration service files"
_m_useruid = "migration record -- the Cypher property path `:Entity.user_uid` names the node property the script rewrote (the label, not the Python class)"
_adr035 = "ADR-035's Pattern-B worked example names the decision-time finance module; no live domain is two-tier today (ADR-092)"
_adr051 = (
    "ADR-051 'Modified files (key)' record -- names the route helper as it stood at decision time"
)
_m_domcfg = "migration record -- Before/After config blocks with KuStatus.COMPLETED.value pre-EntityStatus rename"
_m_domcfg_progress = (
    "migration record -- Before/After config blocks naming the progress flag (since deleted)"
)
_adr023_progress = "ADR-023 decision record -- the class-attribute design it chose, naming the progress flag (since deleted)"
_m_health = "migration record -- enum inventory/table naming KuStatus pre-EntityStatus rename"
_m_lifepath = "migration record -- module inventory naming sel_routes.py (since deleted)"
_m_lateral = "superseded migration record -- code samples left as-written over the deleted tasks_lateral wrapper"
_m_profile = "migration record -- narrates migrating off the legacy ProfileLayout"
_m_uid_alias = "migration record -- its proposed-validation sketch spells per-domain uid aliases (plain `str`), not the type_hints NewType of the same name"
_m_routecfg = (
    "migration record -- as-built 'Key Patterns' naming create_drawer_layout (since deleted)"
)
_m_selroutes = "migration record -- sel_routes.py / create_drawer_layout name the modules being migrated/deleted"
_m_selux = "migration record -- sel_routes verification/procedure commands from the migration"
_sweep_q = "dead-doc-links sweep queue: dated #1224 record of the 'authored, never assigned' finding that led to the deletion"
_trouble = "verbatim ui.daisy_components ImportError strings users search for -- the retired name is the lookup key"
_future_completion = "closed record of the future-completion-date fix -- names the model it found dead, since deleted"
_unread_models = "the unread-models case file -- its method names the models it found read only through another unread one, and its Retired table names each retired model beside the live means that does its job"
_sharing_arc_bases = (
    "closed Submit & Share arc record -- names the bases and inheritors it kept, since deleted"
)
_links_arc = "the Activity Links arc's record of the principle ↔ goal, principle ↔ choice, task ↔ goal and event ↔ principle collapses -- ADR-090, the arc document, ADR-090's INDEX row, the older ADRs that keep the names (ADR-001's 2025 single-query record, ADR-015's 2025-12 rich-query record and its amendment notes, ADR-057's Context paragraph, ADR-026's 2026-02 ingestion record), the closed case files in roadmap/done/ and the closed Cypher-vocabulary sweep name the edge types the arc retired"
_step_templates = "a step names Activities at the template grain only (ADR-091 § S2) -- the ADRs and closed case files that record the step's retired instance edges (BUILDS_HABIT, ASSIGNS_TASK, GUIDED_BY_PRINCIPLE: ADR-026's 2026-02 registry snapshot, ADR-085's G2 gap, ADR-090's O2 and ADR-057's note, ADR-091's amendment, the Activity Links arc and O2 case files, the context-retriever case file's 2026-08-21 record, the closed Cypher-vocabulary sweep, and INDEX's rows for them) name the types they retired"
_moc_intel = "MOC_INTELLIGENCE's one negation line -- names the three retired MOC service names to say none exists"
_m_kuuid = "migration record -- the January 2026 UID migration's inventory and test names the Ku minter the 2026-10-16 ADR-013 amendment retired"
_m_devuser = "migration record -- the January 2026 UID migration's before/after of the dev-user default the 2026-10-24 uid arc residuals deleted"
_m_normuser = "migration record -- the May 2026 canonicalization names the one-time normalizer its script ran, both deleted 2026-10-24"
_update_intents = (
    "closed ADR-066 migration plan -- its Phase 7a step names the base payload it left in place"
)

# The DTO tier retirement (ADR-092): records that name what it deleted.
_dto_ledger = "the DTO tier retirement's ledger (done/) names, stage by stage, every DTO class, helper and config field the arc deleted -- the record of what it retired (ADR-092)"
_dto_adr092 = "ADR-092 names the DTO tier it retires -- the decision is unreadable without the names it removed"
_dto_adr035 = "ADR-035 (superseded by ADR-092) -- its Pattern-A worked example names the DTO the tier then required"
_dto_adr065 = "ADR-065 (superseded) -- its contract text names the DTO as it stood at decision time"
_dto_adr051 = "ADR-051 'New files' record -- names the DTO the decision added; the DTO tier left the code with ADR-092"
_dto_adr067 = "ADR-067's sweep record names a forward reference it found inert, to a DTO since deleted (ADR-092)"
_dto_adr041 = "ADR-041's decision text names the DTOs the unification changed; its Key Files note points at ADR-092, which retired the tier"
_dto_adr_record = "an ADR's decision text names the DTO tier as it stood at decision time; its Status line points at ADR-092, which retired the tier"
_dto_migration = "migration record -- names the DTO classes, helpers and config fields as they stood; the DTO tier left the code with ADR-092"
_dto_investigation = "investigation record (2026-01) -- its solution sketches name the conversion mixin, DTOProtocol and the DTO classes as they stood; the DTO tier left the code with ADR-092"
_dto_done_record = "a closed roadmap record (done/) names the DTO classes, helpers and property-map reads as they stood when its work shipped; the DTO tier retirement deleted them (ADR-092)"
_dto_choices_history = "choices.md § History names the DTO builder the facade door dropped fields through -- a record of the fix; the DTO tier left the code with ADR-092"
_dto_vocab_findings = "the closed SKUEL030 findings record (2026-07) names the traversal read as it stood; it went with the cross-domain reads' property maps (ADR-092 D3)"
_dto_hub_residual = "a struck residual names the DTO conversion its defect lived in -- a record; the DTO tier left the code with ADR-092"
_dto_utc_arc = "the UTC Instants arc's ruling-time survey and finished-PR sections name the parse helpers and DTOs as they stood; the DTO tier retirement deleted them (ADR-092)"

ALLOWED_OCCURRENCES: dict[str, dict[tuple[int, str], Allow]] = {
    "docs/TROUBLESHOOTING.md": {
        (137, "daisy_components"): Allow(_trouble, hits=2),
        (139, "daisy_components"): Allow(_trouble),
        (144, "daisy_components"): Allow(_trouble),
        (144, "from ui.daisy_components import"): Allow(_trouble),
    },
    "docs/architecture/ASKESIS_ARCHITECTURE.md": {
        (463, "activity_rich"): Allow(_askesis_arch),
        (464, "ActivityDataReader"): Allow(_askesis_arch),
        (465, "ActivityReviewService"): Allow(_askesis_arch),
    },
    "docs/architecture/ENTITY_TYPE_ARCHITECTURE.md": {
        (394, "ProcessorType"): Allow(_entity_arch),
        (403, "ProcessorType"): Allow(_entity_arch),
    },
    "docs/decisions/ADR-023-curriculum-baseservice-migration.md": {
        (85, "supports_user_progress"): Allow(_adr023_progress),
        (103, "supports_user_progress"): Allow(_adr023_progress),
        (106, "supports_user_progress"): Allow(_adr023_progress),
        (283, "supports_user_progress"): Allow(_adr023_progress),
        (273, "PathStepDTO"): Allow(_dto_adr_record),
        (273, "dto_class"): Allow(_dto_adr_record),
    },
    "docs/decisions/ADR-028-ku-moc-unified-relationship-migration.md": {
        (65, "KuGraphService"): Allow(_adr028_phases),
        (69, "KuGraphService"): Allow(_adr028_phases),
        (140, "KuType"): Allow(_adr028),
    },
    "docs/decisions/ADR-035-tier-selection-guidelines.md": {
        (444, "ExpenseCreateRequest"): Allow(_adr035),
        (451, "ExpenseDTO"): Allow(_adr035),
        (405, "TaskDTO"): Allow(_dto_adr035),
    },
    # The three ADRs below carry "amended by ADR-088" notes above these lines;
    # anchors follow the file's current line numbers, re-derived from the
    # scanner's report whenever a note is added above them.
    "docs/decisions/ADR-040-teacher-exercise-workflow.md": {
        # The ADR-091 supersession note sits above every anchor here.
        (33, "ProcessorType"): Allow(_adr040),
        (35, "Visibility.TEAM"): Allow(_adr088_2a),
        (36, "SubmissionsSharingService"): Allow(_adr040),
        (63, "ProcessorType"): Allow(_adr040),
        (68, "ProcessorType"): Allow(_adr040),
    },
    "docs/decisions/ADR-041-unified-ku-model.md": {
        (22, "KuStatus"): Allow(_adr041),
        (22, "KuType"): Allow(_adr041),
        (39, "KuStatus"): Allow(_adr041),
        (40, "KuStatus"): Allow(_adr041),
        (42, "KuStatus"): Allow(_adr041),
        (43, "KuStatus"): Allow(_adr041),
        (44, "KuStatus"): Allow(_adr041),
        (54, "KuStatus"): Allow(_adr041),
        (54, "KuType"): Allow(_adr041),
        (55, "KuStatus"): Allow(_adr041),
        (82, "KuStatus"): Allow(_adr041),
        (82, "KuType"): Allow(_adr041),
        (22, "KuDTO"): Allow(_dto_adr041),
        (96, "EntityDTO"): Allow(_dto_adr041),
        (97, "EntityDTO"): Allow(_dto_adr041),
        (97, "GoalDTO"): Allow(_dto_adr041),
        (97, "HabitDTO"): Allow(_dto_adr041),
        (97, "TaskDTO"): Allow(_dto_adr041),
        (97, "UserOwnedDTO"): Allow(_dto_adr041),
        (98, "CurriculumDTO"): Allow(_dto_adr041),
        (98, "EntityDTO"): Allow(_dto_adr041),
        (98, "ExerciseDTO"): Allow(_dto_adr041),
        (98, "LearningPathDTO"): Allow(_dto_adr041),
        (98, "PathStepDTO"): Allow(_dto_adr041),
        (99, "EntityDTO"): Allow(_dto_adr041),
        (99, "ResourceDTO"): Allow(_dto_adr041),
        (139, "KuDTO"): Allow(_dto_adr041),
        (140, "EntityDTO"): Allow(_dto_adr041),
        (140, "UserOwnedDTO"): Allow(_dto_adr041),
    },
    "docs/decisions/ADR-042-privacy-as-first-class-citizen.md": {
        # The §3, §7 and §8 "amended by ADR-088" notes sit above these lines.
        (185, "SubmissionsSharingService"): Allow(_adr042),
        (192, "check_access"): Allow(_adr088_2b),
        (275, "SubmissionsSharingService"): Allow(_adr042),
        (298, "submissions_sharing_service"): Allow(_adr042),
        # §8's sketch lists the access-list member the decision added; the ADR-088 PR 6b
        # note below it records its deletion (Your wall replaces it).
        (193, "get_shared_with("): Allow(_adr088_6b),
    },
    "docs/decisions/ADR-043-intelligence-tier-toggle.md": {
        (46, "JournalOutputService"): Allow(_adr043),
    },
    "docs/decisions/ADR-051-user-interaction-contract.md": {
        (128, "_get_learning_context"): Allow(_adr051),
        (122, "InteractionDTO"): Allow(_dto_adr051),
        (122, "UserOwnedDTO"): Allow(_dto_adr051),
    },
    "docs/decisions/ADR-054-user-entry-unified-submissions.md": {
        # Re-anchored -2 (PR #1045): the execution note above lost 2 net lines when
        # its citation of two vanished plans/ files was removed.
        (110, "EntityType.EXERCISE_SUBMISSION"): Allow(_adr054),
        (110, "EntityType.JE_INPUT"): Allow(_adr054),
        (111, "EntityType.JE_OUTPUT"): Allow(_adr054),
        (150, "ProcessorType"): Allow(_adr054),
        (155, "ProcessorType"): Allow(_adr054),
        (158, "ProcessorType"): Allow(_adr054),
        (160, "ProcessorType"): Allow(_adr054),
        # 306/362/413/491/505 → +4 (2026-09-02): the audience table gained its
        # vault-notes-default-private amendment note; → +1 more the same day when
        # the note grew to name extract_activities. Anchors re-derived from the
        # scanner's report, never by adding the diff's line delta.
        # The §3 and §5 "amended by ADR-088" notes (PR 6a) sit above these lines,
        # and the YAML table's PR 8 note (+8, re-derived from the scanner's report).
        (303, "share_with_groups"): Allow(_adr088_6a),
        (304, "auto_share_to_exercise_groups"): Allow(_adr088_6a),
        (304, "share_with_users"): Allow(_adr088_6a),
        # The §6 "amended by ADR-088" note and the ADR-091 supersession note sit
        # above these lines.
        (337, "check_access"): Allow(_adr088_2b),
        (390, "ProcessorType"): Allow(_adr054),
        (446, "ProcessorType"): Allow(_adr054),
        (497, "ProcessorType"): Allow(_adr054),
        (575, "EntityType.EXERCISE_SUBMISSION"): Allow(_adr054),
        (589, "ProcessorType"): Allow(_adr054),
    },
    "docs/Reviews/SYNC_UNIFICATION_REVIEW.md": {
        (89, "ingest_bundle"): Allow(_review_sync),
        (90, "ingest_bundle"): Allow(_review_sync),
    },
    "docs/decisions/ADR-014-unified-ingestion.md": {
        (284, "ingest_bundle"): Allow(_adr014),
        (284, "BundleStats"): Allow(_adr014),
    },
    "docs/decisions/ADR-038-content-sharing-model.md": {
        # The Service Layer amendment names the two methods that no longer exist
        # (the §3 and §4 ADR-088 notes sit above every anchor in this file).
        (117, "get_shared_with_me_via_groups"): Allow(_sharing_door),
        (117, "verify_shareable"): Allow(_sharing_door),
        # The Service Layer list, the API Layer's "no successor" line and the Phase 4
        # record name the retired check; the Service Layer's ADR-088 note sits above the last two.
        (108, "check_access"): Allow(_adr088_2b),
        (156, "check_access"): Allow(_adr088_2b),
        # 242 / 193: +5 below the API Layer's ADR-088 PR 8 note (re-derived from the
        # scanner's report).
        (242, "check_access"): Allow(_adr088_2b),
        # The Data Model Changes record lists the method the decision added; the
        # Service Layer's ADR-088 PR 2a note (above it) records its deletion.
        (193, "can_view"): Allow(_adr088_2a),
        # The Service Layer list names the access-list methods the decision added; the
        # API Layer's ADR-088 PR 6b note (below the list) records their deletion.
        (109, "get_shared_with("): Allow(_adr088_6b),
        (113, "get_groups_shared_with"): Allow(_adr088_6b),
        (114, "get_user_entries_shared_with_group"): Allow(_adr088_6b),
    },
    "docs/roadmap/request-models-no-door-reads.md": {
        # § How the list was read: the models read only through another unread one.
        (35, "FacetSetRequest"): Allow(_unread_models),
        (35, "SearchQueryRequest"): Allow(_unread_models),
        (36, "UserPreferencesSchema"): Allow(_unread_models),
        # § Retired: one row per model, the ones a doc taught.
        (48, "PauseHabitRequest"): Allow(_unread_models),
        (49, "ResumeHabitRequest"): Allow(_unread_models),
        (51, "HabitCompletionRequest"): Allow(_unread_models),
        (52, "HabitCompletionCreateRequest"): Allow(_unread_models),
        (60, "SearchQueryRequest"): Allow(_unread_models),
        (61, "FacetSetRequest"): Allow(_unread_models),
        (61, "SearchQueryRequest"): Allow(_unread_models),
        (70, "UserPreferencesSchema"): Allow(_unread_models),
    },
    "docs/roadmap/sharing-http-door.md": {
        # The per-method table's two DELETED rows and their backend twins.
        (52, "verify_shareable"): Allow(_sharing_door),
        (52, "query_shareable_status"): Allow(_sharing_door),
        (53, "get_shared_with_me_via_groups"): Allow(_sharing_door),
        (53, "query_shared_with_me_via_groups"): Allow(_sharing_door),
    },
    "docs/decisions/ADR-060-userctx-single-source-of-truth.md": {
        (68, "get_actionable_for_user"): Allow(_adr060),
        (71, "get_goal_aligned_for_user"): Allow(_adr060),
    },
    "docs/decisions/ADR-066-typed-update-intents.md": {
        (168, "update_from"): Allow(_adr066, hits=2),
    },
    "docs/decisions/ADR-070-bidirectional-vault-bridge.md": {
        # Decision 9's two amendment paragraphs (L310, L312) and their changelog rows
        # (L550, L551) — the decision names what it retired. The ADR-091 supersession
        # notes sit above them.
        (310, "/api/ingest/vault"): Allow(_adr070),
        (310, "/api/ingest/domain"): Allow(_adr070),
        (310, "ingest_vault"): Allow(_adr070),
        (310, "dry_run=True"): Allow(_adr070),
        (310, "DryRunPreview"): Allow(_adr070),
        (310, "check_existing_entities"): Allow(_adr070),
        (310, "ingest_user_activities"): Allow(_adr070),
        (310, "/api/ingest/file"): Allow(_adr070),
        (310, "/api/ingest/bundle"): Allow(_adr070),
        (312, "/api/ingest/bundle"): Allow(_adr070),
        (312, "/api/ingest/file"): Allow(_adr070),
        (312, "ingest_bundle"): Allow(_adr070, hits=2),
        (312, "BundleStats"): Allow(_adr070),
        (312, "find_entity_file"): Allow(_adr070),
        (312, "_validate_ingestion_path"): Allow(_adr070),
        (312, "_resolve_allowed_ingestion_roots"): Allow(_adr070),
        (312, "SKUEL_INGESTION_ALLOWED_PATHS"): Allow(_adr070),
        (312, "ingest_nous"): Allow(_adr070),
        (312, "generate_kus_from_moc"): Allow(_adr070),
        (312, "hierarchy_parser"): Allow(_adr070),
        (550, "/api/ingest/vault"): Allow(_adr070),
        (550, "/api/ingest/domain"): Allow(_adr070),
        (550, "ingest_vault"): Allow(_adr070),
        (551, "/api/ingest/file"): Allow(_adr070),
        (551, "/api/ingest/bundle"): Allow(_adr070),
        (551, "ingest_bundle"): Allow(_adr070),
        (551, "BundleStats"): Allow(_adr070),
        (551, "find_entity_file"): Allow(_adr070),
        (551, "_validate_ingestion_path"): Allow(_adr070),
        (551, "SKUEL_INGESTION_ALLOWED_PATHS"): Allow(_adr070),
        (551, "ingest_nous"): Allow(_adr070),
        (551, "generate_kus_from_moc"): Allow(_adr070),
        (551, "hierarchy_parser"): Allow(_adr070),
    },
    "docs/decisions/ADR-073-journals-zero-persistence-vault-memory.md": {
        (129, "Pipeline.JOURNAL"): Allow(_adr073),
    },
    "docs/intelligence/ASKESIS_INTELLIGENCE.md": {
        (361, "ActivityReviewService"): Allow(_askesis_intel),
    },
    "docs/intelligence/MOC_INTELLIGENCE.md": {
        (17, "KuOrganizationService"): Allow(_moc_intel),
        (17, "MOCService"): Allow(_moc_intel),
        (17, "MocNavigationService"): Allow(_moc_intel),
    },
    "docs/migrations/ACTIVITY_UI_CODE_QUALITY_IMPROVEMENTS_2026-01-24.md": {
        (283, "KuStatus"): Allow(_m_actui),
        (284, "KuStatus"): Allow(_m_actui),
        (288, "KuStatus"): Allow(_m_actui),
    },
    "docs/migrations/DOMAINCONFIG_MIGRATION_COMPLETE.md": {
        (31, "KuStatus"): Allow(_m_domcfg),
        (44, "KuStatus"): Allow(_m_domcfg),
        (156, "KuStatus"): Allow(_m_domcfg),
        (164, "KuStatus"): Allow(_m_domcfg),
        (284, "KuStatus"): Allow(_m_domcfg),
        (312, "KuStatus"): Allow(_m_domcfg),
        (144, "supports_user_progress"): Allow(_m_domcfg_progress),
        (294, "supports_user_progress"): Allow(_m_domcfg_progress),
        (32, "TaskDTO"): Allow(_dto_migration),
        (32, "dto_class"): Allow(_dto_migration),
        (40, "TaskDTO"): Allow(_dto_migration),
        (40, "dto_class"): Allow(_dto_migration),
        (111, "dto_class"): Allow(_dto_migration),
        (152, "TaskDTO"): Allow(_dto_migration),
        (152, "dto_class"): Allow(_dto_migration),
        (160, "GoalDTO"): Allow(_dto_migration),
        (160, "dto_class"): Allow(_dto_migration),
        (285, "TaskDTO"): Allow(_dto_migration),
        (285, "dto_class"): Allow(_dto_migration),
        (308, "TaskDTO"): Allow(_dto_migration),
        (308, "dto_class"): Allow(_dto_migration),
    },
    "docs/migrations/DOMAIN_BACKENDS_POSITION_2_COMPLETE_2026-03-01.md": {
        (34, "submissions_sharing_service"): Allow(_m_backends),
        (58, "submissions_sharing_service"): Allow(_m_backends),
        (69, "check_access"): Allow(_adr088_2b),
        (70, "verify_shareable"): Allow(_m_backends),
        (147, "progress_feedback_generator"): Allow(_m_backends),
        (148, "activity_review_service.py"): Allow(_m_backends),
        (159, "submissions_sharing_service"): Allow(_m_backends),
        (196, "ExpensePure"): Allow(_m_backends),
    },
    "docs/migrations/DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md": {
        (714, "create_drawer_layout"): Allow(_m_routecfg),
        (767, "create_drawer_layout"): Allow(_m_routecfg),
        (885, "create_drawer_layout"): Allow(_m_routecfg),
        (907, "create_drawer_layout"): Allow(_m_routecfg),
    },
    "docs/migrations/LATERAL_RELATIONSHIPS_COMPLETE_2026-01-31.md": {
        (650, "get_blocking_tasks"): Allow(_m_lateral),
        (692, "get_blocking_tasks"): Allow(_m_lateral),
        (693, "get_blocking_tasks"): Allow(_m_lateral),
    },
    "docs/migrations/LIFEPATH_DOCUMENTATION_UPDATES_2026-02-03.md": {
        (99, "sel_routes"): Allow(_m_lifepath),
        (110, "sel_routes"): Allow(_m_lifepath),
    },
    "docs/migrations/PROFILE_HUB_MODERNIZATION_2026-02-01.md": {
        (17, "ProfileLayout"): Allow(_m_profile),
        (59, "ProfileLayout"): Allow(_m_profile),
        (122, "ProfileLayout"): Allow(_m_profile),
    },
    "docs/migrations/SEL_ROUTES_MIGRATION_2026-02-03.md": {
        (34, "sel_routes"): Allow(_m_selroutes),
        (44, "sel_routes"): Allow(_m_selroutes),
        (71, "sel_routes"): Allow(_m_selroutes),
        (94, "sel_routes"): Allow(_m_selroutes),
        (99, "sel_routes"): Allow(_m_selroutes),
        (182, "create_drawer_layout"): Allow(_m_selroutes),
        (382, "sel_routes"): Allow(_m_selroutes),
        (385, "sel_routes"): Allow(_m_selroutes),
        (395, "sel_routes"): Allow(_m_selroutes),
        (401, "sel_routes"): Allow(_m_selroutes, hits=2),
    },
    "docs/migrations/SEL_UX_MODERNIZATION_2026-02-03.md": {
        (159, "sel_routes"): Allow(_m_selux),
        (218, "sel_routes"): Allow(_m_selux),
        (381, "sel_routes"): Allow(_m_selux, hits=2),
        (390, "sel_routes"): Allow(_m_selux),
    },
    "docs/migrations/UID_STANDARDIZATION_MIGRATION_2026-01-30.md": {
        (39, "generate_knowledge_uid"): Allow(_m_kuuid),
        (141, "DEFAULT_DEV_USER"): Allow(_m_devuser, hits=2),
        (144, "DEFAULT_DEV_USER"): Allow(_m_devuser, hits=2),
        (151, "DEFAULT_DEV_USER"): Allow(_m_devuser),
        (154, "DEFAULT_DEV_USER"): Allow(_m_devuser),
        (542, "TaskUID"): Allow(_m_uid_alias),
        (124, "generate_knowledge_uid"): Allow(_m_kuuid),
        (594, "generate_knowledge_uid"): Allow(_m_kuuid),
        (596, "generate_knowledge_uid"): Allow(_m_kuuid),
    },
    "docs/migrations/UNIVERSAL_HIERARCHICAL_PATTERN_FINAL_2026-01-30.md": {
        (262, "generate_knowledge_uid"): Allow(_m_kuuid),
    },
    "docs/migrations/USER_UID_CANONICALIZATION_2026-05.md": {
        (30, "normalize_user_uid"): Allow(_m_normuser),
        (42, "Entity.user_uid"): Allow(_m_useruid),
    },
    "docs/migrations/assignments-refactoring-2026-01-25.md": {
        (62, "ProcessorType"): Allow(_m_assign),
    },
    "docs/migrations/health-score-enum-improvement-2026-01-25.md": {
        (135, "KuStatus"): Allow(_m_health),
        (200, "KuStatus"): Allow(_m_health),
    },
    "docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md": {
        (184, "submissions_sharing_service"): Allow(_m2a),
    },
    # The arc's record, granted in bulk because naming the retired identifier IS the
    # finding. Every anchor re-derived from the scanner's own report (scan_file over the
    # file), never by adding a diff delta — the file is a closed record, so they hold.
    "docs/roadmap/done/submission-sharing-arc.md": {
        (437, "verify_teacher_has_group_access"): Allow(_review_gate_name),
        (580, "ResponseBase"): Allow(_sharing_arc_bases),
        (580, "ListResponseBase"): Allow(_sharing_arc_bases),
        (581, "TaskResponse"): Allow(_sharing_arc_bases),
        (519, "dto_helpers"): Allow(_dto_done_record),
        (1659, "dto_helpers"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/task-update-future-completion-date.md": {
        (43, "TaskStatusUpdateRequest"): Allow(_future_completion),
    },
    "docs/roadmap/done/update-intents.md": {
        (287, "BaseUpdatePayload"): Allow(_update_intents),
        (208, "PrincipleDTO"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/docs-defiction-pass.md": {
        (62, "sel_routes"): Allow(_defiction),
        (92, "UnifiedUserContext"): Allow(_defiction),
        (95, "Entity.user_uid"): Allow(_defiction),
        (95, "_get_learning_context"): Allow(_defiction),
        (210, "UnifiedUserContext"): Allow(_defiction),
        (211, "DomainConfig.cross_domain_relationship_types"): Allow(_defiction),
        (211, "Entity.user_uid"): Allow(_defiction),
        (211, "_get_learning_context"): Allow(_defiction),
        (353, "OwnershipRouteFactory"): Allow(_defiction),
        (353, "require_ownership_query"): Allow(_defiction),
        (353, "with_ownership"): Allow(_defiction),
        (354, "KuOrganizationService"): Allow(_defiction),
        (355, "DomainConfig.cross_domain_relationship_types"): Allow(_defiction),
        (355, "Entity.user_uid"): Allow(_defiction),
        (355, "ExpenseCreateRequest"): Allow(_defiction),
        (355, "ExpenseDTO"): Allow(_defiction),
        (355, "ExpensePure"): Allow(_defiction),
        (355, "MOCService"): Allow(_defiction),
        (355, "MocNavigationService"): Allow(_defiction),
        (355, "UnifiedUserContext"): Allow(_defiction),
        (355, "_get_learning_context"): Allow(_defiction),
        (356, "/api/ingest/domain"): Allow(_defiction),
        (380, "Entity.user_uid"): Allow(_defiction),
        (380, "UnifiedUserContext"): Allow(_defiction),
        (381, "DomainConfig.cross_domain_relationship_types"): Allow(_defiction),
        (382, "_get_learning_context"): Allow(_defiction),
        (383, "ExpenseCreateRequest"): Allow(_defiction),
        (383, "ExpenseDTO"): Allow(_defiction),
        (383, "ExpensePure"): Allow(_defiction),
        (383, "MOCService"): Allow(_defiction),
        (383, "MocNavigationService"): Allow(_defiction),
    },
    "docs/roadmap/symbol-claims-in-docs.md": {
        (79, "DomainConfig.cross_domain_relationship_types"): Allow(_symbol_queue),
        (79, "UnifiedUserContext"): Allow(_symbol_queue),
    },
    "docs/roadmap/done/feedback-loop-ux-arc2.md": {
        (130, "NEEDS_REVIEW_STATUSES"): Allow(_ux_arc2),
    },
    "docs/roadmap/done/dead-doc-links-sweep-queue.md": {
        # 219 → 241: § "Named, still queued" above it gained the `/journals/browse`
        # lead (#1255, 2026-09-04). Anchor re-derived from the scanner's report,
        # never by adding the diff's line delta.
        (241, "Pipeline.JOURNAL"): Allow(_sweep_q),
    },
    # The Activity Links arc's records of the principle ↔ goal, principle ↔ choice,
    # task ↔ goal and event ↔ principle collapses. Anchors are the scanner's own report (--verbose), re-derived whenever a
    # line above them moves.
    "docs/INDEX.md": {
        (316, "FULFILLS_GOAL"): Allow(_links_arc),
        (316, "GUIDES_CHOICE"): Allow(_links_arc),
        (316, "GUIDES_GOAL"): Allow(_links_arc),
        (316, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (316, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (316, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates, hits=2),
        (449, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
    },
    "docs/decisions/ADR-015-mega-query-rich-queries-completion.md": {
        (25, "GUIDES_GOAL"): Allow(_links_arc),
        (92, "GUIDES_GOAL"): Allow(_links_arc),
        (93, "GUIDES_CHOICE"): Allow(_links_arc),
        (102, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (86, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (35, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (35, "practiced_habits"): Allow(_links_arc),
    },
    "docs/decisions/ADR-026-unified-relationship-registry.md": {
        (348, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (358, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (297, "BUILDS_HABIT"): Allow(_step_templates, hits=3),
        (298, "ASSIGNS_TASK"): Allow(_step_templates, hits=3),
        (98, "dto_class"): Allow(_dto_adr_record),
    },
    "docs/decisions/ADR-057-activity-domain-sibling-signals.md": {
        (43, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (43, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (81, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (91, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
    },
    "docs/decisions/ADR-090-one-link-per-fact-a-view-per-domain.md": {
        (55, "GUIDES_GOAL"): Allow(_links_arc),
        (56, "GUIDES_CHOICE"): Allow(_links_arc),
        (56, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (61, "FULFILLS_GOAL"): Allow(_links_arc),
        (64, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (66, "practiced_habits"): Allow(_links_arc),
        (70, "GUIDES_GOAL"): Allow(_links_arc),
        (71, "GUIDES_CHOICE"): Allow(_links_arc),
        (73, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (74, "FULFILLS_GOAL"): Allow(_links_arc),
        (173, "GUIDES_GOAL"): Allow(_links_arc),
        (174, "FULFILLS_GOAL"): Allow(_links_arc),
        (174, "GUIDES_CHOICE"): Allow(_links_arc),
        (174, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (174, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (176, "FULFILLS_GOAL"): Allow(_links_arc),
        (176, "practiced_habits"): Allow(_links_arc),
        (264, "GUIDES_CHOICE"): Allow(_links_arc),
        (264, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (265, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (276, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (280, "GUIDES_CHOICE"): Allow(_links_arc),
        (280, "GUIDES_GOAL"): Allow(_links_arc),
        (281, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (281, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (282, "practiced_habits"): Allow(_links_arc),
        (307, "GUIDES_GOAL"): Allow(_links_arc),
        (313, "GUIDES_CHOICE"): Allow(_links_arc),
        (314, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (319, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (17, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (55, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (70, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (173, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (183, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (186, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (187, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (192, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (253, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (271, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (275, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (276, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (289, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (302, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (308, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (326, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
    },
    "docs/decisions/ADR-001-unified-user-context-single-query.md": {
        (93, "FULFILLS_GOAL"): Allow(_links_arc),
        (401, "FULFILLS_GOAL"): Allow(_links_arc),
    },
    "docs/patterns/CYPHER_VOCABULARY_FINDINGS.md": {
        (476, "FULFILLS_GOAL"): Allow(_links_arc),
        (912, "ASSIGNS_TASK"): Allow(_step_templates),
        (912, "BUILDS_HABIT"): Allow(_step_templates),
        (913, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (468, "get_batch_cross_domain_context"): Allow(_dto_vocab_findings),
        (797, "get_batch_cross_domain_context"): Allow(_dto_vocab_findings),
    },
    "docs/roadmap/done/activity-links-arc.md": {
        (24, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (54, "FULFILLS_GOAL"): Allow(_links_arc),
        (56, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (71, "GUIDES_GOAL"): Allow(_links_arc),
        (72, "GUIDES_CHOICE"): Allow(_links_arc),
        (72, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (74, "FULFILLS_GOAL"): Allow(_links_arc, hits=2),
        (78, "PRACTICED_AT_EVENT"): Allow(_links_arc, hits=2),
        (78, "practiced_habits"): Allow(_links_arc),
        (79, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (79, "practiced_habits"): Allow(_links_arc),
        (123, "FULFILLS_GOAL"): Allow(_links_arc),
        (161, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (171, "GUIDES_GOAL"): Allow(_links_arc),
        (172, "GUIDES_CHOICE"): Allow(_links_arc),
        (172, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (176, "FULFILLS_GOAL"): Allow(_links_arc),
        (183, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (197, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (202, "practiced_habits"): Allow(_links_arc),
        (204, "practiced_habits"): Allow(_links_arc),
        (224, "GUIDES_GOAL"): Allow(_links_arc),
        (228, "FULFILLS_GOAL"): Allow(_links_arc),
        (233, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (242, "FULFILLS_GOAL"): Allow(_links_arc),
        (246, "FULFILLS_GOAL"): Allow(_links_arc),
        (254, "FULFILLS_GOAL"): Allow(_links_arc),
        (256, "GUIDES_GOAL"): Allow(_links_arc),
        (333, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (334, "FULFILLS_GOAL"): Allow(_links_arc),
        (335, "GUIDES_GOAL"): Allow(_links_arc),
        (346, "FULFILLS_GOAL"): Allow(_links_arc),
        (367, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (378, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (399, "FULFILLS_GOAL"): Allow(_links_arc),
        (489, "FULFILLS_GOAL"): Allow(_links_arc),
        (496, "FULFILLS_GOAL"): Allow(_links_arc),
        (557, "GUIDES_GOAL"): Allow(_links_arc),
        (558, "GUIDES_CHOICE"): Allow(_links_arc),
        (558, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (559, "FULFILLS_GOAL"): Allow(_links_arc),
        (560, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (560, "practiced_habits"): Allow(_links_arc),
        (671, "GUIDES_GOAL"): Allow(_links_arc),
        (678, "GUIDES_GOAL"): Allow(_links_arc),
        (732, "GUIDES_CHOICE"): Allow(_links_arc),
        (733, "INFORMED_BY_PRINCIPLE"): Allow(_links_arc),
        (786, "FULFILLS_GOAL"): Allow(_links_arc),
        (805, "FULFILLS_GOAL"): Allow(_links_arc),
        (807, "FULFILLS_GOAL"): Allow(_links_arc),
        (812, "FULFILLS_GOAL"): Allow(_links_arc),
        (870, "FULFILLS_GOAL"): Allow(_links_arc),
        (872, "FULFILLS_GOAL"): Allow(_links_arc),
        (882, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (883, "practiced_habits"): Allow(_links_arc),
        (901, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (902, "practiced_habits"): Allow(_links_arc),
        (903, "practiced_habits"): Allow(_links_arc),
        (917, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (921, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (922, "PRACTICED_AT_EVENT"): Allow(_links_arc),
        (16, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (25, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (71, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (97, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (115, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (171, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (223, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (230, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (255, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (259, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (350, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (557, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (561, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates, hits=2),
        (573, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (673, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (678, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (715, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (776, "get_batch_cross_domain_context"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/goal-progress-reads-an-unwritten-edge.md": {
        (29, "FULFILLS_GOAL"): Allow(_links_arc),
        (32, "FULFILLS_GOAL"): Allow(_links_arc),
        (65, "FULFILLS_GOAL"): Allow(_links_arc),
        (82, "FULFILLS_GOAL"): Allow(_links_arc),
        (123, "FULFILLS_GOAL"): Allow(_links_arc),
    },
    "docs/roadmap/done/goal-progress-recompute-lost-update.md": {
        (57, "FULFILLS_GOAL"): Allow(_links_arc),
        (85, "FULFILLS_GOAL"): Allow(_links_arc),
        (86, "TaskDTO"): Allow(_dto_done_record),
        (87, "TaskTemplateDTO"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/goal-tally-membership-changes.md": {
        (72, "FULFILLS_GOAL"): Allow(_links_arc),
    },
    "docs/roadmap/done/habit-event-scheduler-dead-goal-stamp.md": {
        (61, "FULFILLS_GOAL"): Allow(_links_arc),
        (18, "EventDTO"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/pathstep-guided-by-principle.md": {
        (2, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (8, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (11, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (14, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (23, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (32, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (47, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
    },
    "docs/roadmap/context-retriever-write-only-fields.md": {
        (18, "ASSIGNS_TASK"): Allow(_step_templates),
        (18, "BUILDS_HABIT"): Allow(_step_templates),
        (19, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (115, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (121, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (124, "ASSIGNS_TASK"): Allow(_step_templates),
        (124, "BUILDS_HABIT"): Allow(_step_templates),
        (125, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (133, "BUILDS_HABIT"): Allow(_step_templates),
        (133, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (149, "ASSIGNS_TASK"): Allow(_step_templates),
        (149, "BUILDS_HABIT"): Allow(_step_templates),
        (149, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (187, "BUILDS_HABIT"): Allow(_step_templates),
        (191, "BUILDS_HABIT"): Allow(_step_templates),
        (215, "BUILDS_HABIT"): Allow(_step_templates),
        (384, "BUILDS_HABIT"): Allow(_step_templates),
        (386, "ASSIGNS_TASK"): Allow(_step_templates),
        (388, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (424, "BUILDS_HABIT"): Allow(_step_templates),
        (461, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (465, "BUILDS_HABIT"): Allow(_step_templates),
        (465, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (472, "BUILDS_HABIT"): Allow(_step_templates),
        (473, "ASSIGNS_TASK"): Allow(_step_templates),
        (475, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (477, "BUILDS_HABIT"): Allow(_step_templates),
        (486, "BUILDS_HABIT"): Allow(_step_templates),
        (507, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (519, "BUILDS_HABIT"): Allow(_step_templates),
    },
    "docs/decisions/ADR-091-one-door-for-curriculum.md": {
        (130, "ASSIGNS_TASK"): Allow(_step_templates),
        (130, "BUILDS_HABIT"): Allow(_step_templates),
        (131, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
        (396, "ASSIGNS_TASK"): Allow(_step_templates),
        (396, "BUILDS_HABIT"): Allow(_step_templates),
        (396, "GUIDED_BY_PRINCIPLE"): Allow(_step_templates),
    },
    "docs/decisions/ADR-085-ownership-read-enforcement-contract.md": {
        (208, "ASSIGNS_TASK"): Allow(_step_templates),
        (208, "BUILDS_HABIT"): Allow(_step_templates),
    },
    "docs/decisions/ADR-083-qwen-bge-end-state-commitment.md": {
        (101, "DEFAULT_CHAT_MODEL"): Allow(_adr083),
    },
    "docs/decisions/ADR-024-base-intelligence-service-migration.md": {
        (175, "dto_class"): Allow(_dto_adr_record),
        (486, "TaskDTO"): Allow(_dto_adr_record),
        (489, "TaskDTO"): Allow(_dto_adr_record),
        (489, "dto_class"): Allow(_dto_adr_record),
    },
    "docs/decisions/ADR-025-service-consolidation-patterns.md": {
        (38, "dto_class"): Allow(_dto_adr_record),
        (261, "TaskDTO"): Allow(_dto_adr_record),
        (261, "dto_class"): Allow(_dto_adr_record),
    },
    "docs/decisions/ADR-031-baseservice-mixin-decomposition.md": {
        (63, "ConversionHelpersMixin"): Allow(_dto_adr_record),
        (78, "conversion_helpers_mixin"): Allow(_dto_adr_record),
        (195, "ConversionHelpersMixin"): Allow(_dto_adr_record),
        (211, "DTOProtocol"): Allow(_dto_adr_record),
        (211, "dto_class"): Allow(_dto_adr_record),
        (219, "dto_class"): Allow(_dto_adr_record),
        (301, "TaskDTO"): Allow(_dto_adr_record),
        (301, "dto_class"): Allow(_dto_adr_record),
    },
    "docs/decisions/ADR-037-embedding-infrastructure-separation.md": {
        (29, "TaskDTO"): Allow(_dto_adr_record),
        (30, "GoalDTO"): Allow(_dto_adr_record),
        (61, "dto_from_dict"): Allow(_dto_adr_record),
        (64, "dto_from_dict"): Allow(_dto_adr_record),
        (64, "dto_helpers"): Allow(_dto_adr_record),
        (82, "TaskDTO"): Allow(_dto_adr_record),
        (83, "GoalDTO"): Allow(_dto_adr_record),
        (84, "HabitDTO"): Allow(_dto_adr_record),
        (85, "EventDTO"): Allow(_dto_adr_record),
        (86, "ChoiceDTO"): Allow(_dto_adr_record),
        (87, "PrincipleDTO"): Allow(_dto_adr_record),
        (90, "CurriculumDTO"): Allow(_dto_adr_record),
        (136, "dto_from_dict"): Allow(_dto_adr_record),
        (145, "dto_from_dict"): Allow(_dto_adr_record),
        (193, "dto_helpers"): Allow(_dto_adr_record),
        (204, "dto_from_dict"): Allow(_dto_adr_record),
    },
    "docs/decisions/ADR-065-functional-inference-contract.md": {
        (41, "TaskDTO"): Allow(_dto_adr065),
        (42, "TaskDTO"): Allow(_dto_adr065),
        (101, "TaskDTO"): Allow(_dto_adr065),
        (103, "TaskDTO"): Allow(_dto_adr065),
        (139, "TaskDTO"): Allow(_dto_adr065),
        (156, "TaskDTO"): Allow(_dto_adr065),
        (213, "TaskDTO"): Allow(_dto_adr065),
        (217, "TaskDTO"): Allow(_dto_adr065),
        (234, "TaskDTO"): Allow(_dto_adr065),
    },
    "docs/decisions/ADR-067-dependency-upgrade-policy.md": {
        (726, "TaskDTO"): Allow(_dto_adr067),
    },
    "docs/decisions/ADR-092-one-model-one-reader.md": {
        (46, "TaskDTO"): Allow(_dto_adr092),
        (150, "CurriculumDTO"): Allow(_dto_adr092),
        (150, "EntityDTO"): Allow(_dto_adr092),
        (150, "UserOwnedDTO"): Allow(_dto_adr092),
        (151, "dto_class"): Allow(_dto_adr092),
        (152, "DTOProtocol"): Allow(_dto_adr092),
        (278, "TaskDTO"): Allow(_dto_adr092),
        (282, "_insight_from_node"): Allow(_dto_adr092),
        (332, "dto_class"): Allow(_dto_adr092),
    },
    "docs/domains/choices.md": {
        (265, "ChoiceDTO"): Allow(_dto_choices_history),
    },
    "docs/investigations/PROTOCOL_MIXIN_ALIGNMENT_SOLUTIONS.md": {
        (18, "ConversionOperations"): Allow(_dto_investigation),
        (19, "ConversionOperations"): Allow(_dto_investigation),
        (24, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (25, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (46, "conversion_helpers_mixin"): Allow(_dto_investigation),
        (51, "ConversionOperations"): Allow(_dto_investigation),
        (54, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (54, "ConversionOperations"): Allow(_dto_investigation),
        (59, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (59, "ConversionOperations"): Allow(_dto_investigation),
        (85, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (85, "ConversionOperations"): Allow(_dto_investigation),
        (86, "ConversionOperations"): Allow(_dto_investigation),
        (162, "conversion_helpers_mixin"): Allow(_dto_investigation),
        (167, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (207, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (207, "ConversionOperations"): Allow(_dto_investigation),
        (208, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (209, "ConversionOperations"): Allow(_dto_investigation),
        (212, "ConversionOperations"): Allow(_dto_investigation),
        (216, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (217, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (220, "ConversionOperations"): Allow(_dto_investigation),
        (221, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (250, "ConversionOperations"): Allow(_dto_investigation),
        (254, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (258, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (259, "ConversionOperations"): Allow(_dto_investigation),
        (260, "ConversionOperations"): Allow(_dto_investigation),
        (263, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (264, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (288, "conversion_helpers_mixin"): Allow(_dto_investigation),
        (290, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (299, "ConversionOperations"): Allow(_dto_investigation),
        (301, "ConversionOperations"): Allow(_dto_investigation),
        (304, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (304, "ConversionOperations"): Allow(_dto_investigation),
        (325, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (325, "ConversionOperations"): Allow(_dto_investigation),
        (378, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (378, "ConversionOperations"): Allow(_dto_investigation),
        (506, "conversion_helpers_mixin"): Allow(_dto_investigation),
        (511, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (520, "dto_class"): Allow(_dto_investigation),
        (531, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (532, "ConversionOperations"): Allow(_dto_investigation),
        (535, "conversion_helpers_mixin"): Allow(_dto_investigation),
        (538, "ConversionOperations"): Allow(_dto_investigation),
        (542, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (542, "ConversionOperations"): Allow(_dto_investigation),
        (555, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (564, "ConversionOperations"): Allow(_dto_investigation),
        (574, "ConversionHelpersMixin"): Allow(_dto_investigation),
        (574, "ConversionOperations"): Allow(_dto_investigation),
        (646, "conversion_helpers_mixin"): Allow(_dto_investigation),
    },
    "docs/migrations/BASESERVICE_IMPROVEMENTS_2026-01-29.md": {
        (21, "_ensure_configured_for_search"): Allow(_dto_migration),
        (51, "dto_class"): Allow(_dto_migration),
        (71, "ConversionHelpersMixin"): Allow(_dto_migration),
        (86, "conversion_helpers_mixin"): Allow(_dto_migration),
        (102, "dto_class"): Allow(_dto_migration, hits=2),
        (235, "_ensure_configured_for_search"): Allow(_dto_migration),
        (280, "conversion_helpers_mixin"): Allow(_dto_migration),
    },
    "docs/migrations/EMBEDDING_INFRASTRUCTURE_ALIGNMENT_2026-02-01.md": {
        (15, "TaskDTO"): Allow(_dto_migration),
        (16, "GoalDTO"): Allow(_dto_migration),
        (28, "dto_from_dict"): Allow(_dto_migration),
        (34, "dto_from_dict"): Allow(_dto_migration),
        (47, "dto_from_dict"): Allow(_dto_migration),
        (54, "dto_from_dict"): Allow(_dto_migration),
        (62, "dto_from_dict"): Allow(_dto_migration),
        (64, "dto_helpers"): Allow(_dto_migration),
        (94, "dto_from_dict"): Allow(_dto_migration),
        (107, "parse_datetime_fields"): Allow(_dto_migration),
        (108, "parse_enum_field"): Allow(_dto_migration),
        (109, "ensure_list_fields"): Allow(_dto_migration),
        (117, "dto_from_dict"): Allow(_dto_migration),
        (134, "dto_helpers"): Allow(_dto_migration),
        (142, "dto_from_dict"): Allow(_dto_migration),
        (155, "dto_from_dict"): Allow(_dto_migration),
        (168, "dto_from_dict"): Allow(_dto_migration),
        (194, "dto_helpers"): Allow(_dto_migration),
        (201, "dto_from_dict"): Allow(_dto_migration),
    },
    "docs/migrations/PROTOCOL_MIXIN_ALIGNMENT_COMPLETE_2026-01-29.md": {
        (41, "dto_class"): Allow(_dto_migration),
        (42, "dto_class"): Allow(_dto_migration),
        (43, "dto_class"): Allow(_dto_migration),
        (84, "include_properties"): Allow(_dto_migration),
        (137, "conversion_helpers_mixin"): Allow(_dto_migration),
        (215, "conversion_helpers_mixin"): Allow(_dto_migration),
        (220, "ConversionOperations"): Allow(_dto_migration),
        (232, "conversion_helpers_mixin"): Allow(_dto_migration),
    },
    "docs/roadmap/done/activity-templates-vault-door.md": {
        (64, "jsonable_to_offset"): Allow(_dto_done_record),
        (76, "jsonable_to_offset"): Allow(_dto_done_record),
        (81, "jsonable_to_offset"): Allow(_dto_done_record),
        (88, "jsonable_to_offset"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/backend-typing-follow-on.md": {
        (32, "dto_class"): Allow(_dto_done_record),
        (45, "dto_class"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/py314-annotation-sweeps.md": {
        (50, "TaskDTO"): Allow(_dto_done_record),
        (55, "EventDTO"): Allow(_dto_done_record),
        (55, "TaskDTO"): Allow(_dto_done_record),
    },
    "docs/roadmap/done/substance-write-grain.md": {
        (135, "KuDTO"): Allow(_dto_done_record),
    },
    "docs/roadmap/hub-methods-residuals.md": {
        (42, "EventDTO"): Allow(_dto_hub_residual),
    },
    "docs/roadmap/utc-instants-arc.md": {
        (213, "_as_datetime"): Allow(_dto_utc_arc),
        (435, "UserPreferencesDTO"): Allow(_dto_utc_arc),
        (758, "dto_helpers"): Allow(_dto_utc_arc),
        (759, "_as_date"): Allow(_dto_utc_arc),
        (804, "_as_datetime"): Allow(_dto_utc_arc),
        (943, "_as_datetime"): Allow(_dto_utc_arc),
        (962, "_as_datetime"): Allow(_dto_utc_arc),
    },
    "docs/roadmap/done/dto-tier-retirement.md": {
        (52, "TaskDTO"): Allow(_dto_ledger),
        (64, "PathStepDTO"): Allow(_dto_ledger),
        (64, "dto_converters"): Allow(_dto_ledger),
        (66, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (66, "ConversionOperations"): Allow(_dto_ledger),
        (66, "DTOProtocol"): Allow(_dto_ledger),
        (66, "DomainModelClassProtocol"): Allow(_dto_ledger),
        (66, "KnowledgeUnitDTO"): Allow(_dto_ledger),
        (66, "_ensure_configured_for_search"): Allow(_dto_ledger),
        (66, "_ensure_conversion_classes"): Allow(_dto_ledger),
        (66, "dto_class"): Allow(_dto_ledger),
        (67, "GroupDTO"): Allow(_dto_ledger),
        (67, "dto_helpers"): Allow(_dto_ledger),
        (68, "GroupDTO"): Allow(_dto_ledger),
        (68, "dto_helpers"): Allow(_dto_ledger),
        (68, "enum_fields_for"): Allow(_dto_ledger),
        (69, "parse_datetime_field"): Allow(_dto_ledger),
        (70, "include_properties"): Allow(_dto_ledger),
        (71, "read_entity_fields"): Allow(_dto_ledger),
        (127, "DTOProtocol"): Allow(_dto_ledger),
        (127, "dto_class"): Allow(_dto_ledger),
        (141, "_from_dto"): Allow(_dto_ledger),
        (142, "_from_dto"): Allow(_dto_ledger),
        (149, "DTOConvertible"): Allow(_dto_ledger),
        (149, "DomainModelConvertible"): Allow(_dto_ledger),
        (149, "conversion_protocols"): Allow(_dto_ledger),
        (152, "EntityDTO"): Allow(_dto_ledger),
        (153, "dto_helpers"): Allow(_dto_ledger),
        (154, "dto_from_dict"): Allow(_dto_ledger),
        (154, "dto_to_dict"): Allow(_dto_ledger),
        (156, "dto_from_dict"): Allow(_dto_ledger),
        (156, "dto_to_dict"): Allow(_dto_ledger),
        (157, "dto_to_dict"): Allow(_dto_ledger),
        (157, "ensure_dict_fields"): Allow(_dto_ledger),
        (157, "parse_datetime_fields"): Allow(_dto_ledger),
        (158, "parse_datetime_field"): Allow(_dto_ledger),
        (159, "domain_to_dto"): Allow(_dto_ledger),
        (161, "parse_enum_field"): Allow(_dto_ledger),
        (164, "jsonable_to_offset"): Allow(_dto_ledger),
        (167, "jsonable_to_offset"): Allow(_dto_ledger),
        (172, "GroupDTO"): Allow(_dto_ledger),
        (173, "group_dto_to_pure"): Allow(_dto_ledger),
        (173, "group_pure_to_dto"): Allow(_dto_ledger),
        (174, "dto_class"): Allow(_dto_ledger),
        (179, "JournalReportDTO"): Allow(_dto_ledger),
        (179, "JournalSubmissionDTO"): Allow(_dto_ledger),
        (179, "UserEntryDTO"): Allow(_dto_ledger),
        (180, "KuDTO"): Allow(_dto_ledger),
        (207, "_from_dto"): Allow(_dto_ledger),
        (209, "ensure_list_field"): Allow(_dto_ledger),
        (211, "_from_dto"): Allow(_dto_ledger),
        (216, "dto_from_dict"): Allow(_dto_ledger),
        (220, "dto_class"): Allow(_dto_ledger),
        (226, "update_from"): Allow(_dto_ledger),
        (227, "dto_from_dict"): Allow(_dto_ledger),
        (233, "convert_dates_to_iso"): Allow(_dto_ledger),
        (234, "dto_to_dict"): Allow(_dto_ledger),
        (239, "parse_date_field"): Allow(_dto_ledger),
        (239, "parse_time_field"): Allow(_dto_ledger),
        (240, "ensure_dict_field"): Allow(_dto_ledger),
        (240, "parse_datetime_field"): Allow(_dto_ledger),
        (255, "ActivityReportDTO"): Allow(_dto_ledger),
        (265, "Entity.from_dto"): Allow(_dto_ledger),
        (268, "HabitCompletionDTO"): Allow(_dto_ledger),
        (302, "TaskDTO"): Allow(_dto_ledger),
        (304, "EventDTO"): Allow(_dto_ledger),
        (385, "UserDTO"): Allow(_dto_ledger),
        (385, "UserPreferencesDTO"): Allow(_dto_ledger),
        (386, "PrincipleReflectionDTO"): Allow(_dto_ledger),
        (387, "AskesisCreateDTO"): Allow(_dto_ledger),
        (387, "AskesisUpdateDTO"): Allow(_dto_ledger),
        (388, "AskesisDTO"): Allow(_dto_ledger),
        (389, "HabitCompletionDTO"): Allow(_dto_ledger),
        (390, "GroupDTO"): Allow(_dto_ledger),
        (390, "dto_class"): Allow(_dto_ledger, hits=3),
        (390, "group_dto_to_pure"): Allow(_dto_ledger),
        (390, "group_pure_to_dto"): Allow(_dto_ledger),
        (391, "AnalyticsSummaryDTO"): Allow(_dto_ledger),
        (391, "dto_to_summary"): Allow(_dto_ledger),
        (392, "SearchResultDTO"): Allow(_dto_ledger),
        (437, "dto_class"): Allow(_dto_ledger),
        (437, "dto_converters"): Allow(_dto_ledger),
        (438, "EventDTO"): Allow(_dto_ledger),
        (438, "TaskDTO"): Allow(_dto_ledger),
        (440, "conversion_protocols"): Allow(_dto_ledger),
        (440, "dto_class"): Allow(_dto_ledger, hits=2),
        (459, "TaskDTO"): Allow(_dto_ledger),
        (460, "dto_converters"): Allow(_dto_ledger),
        (473, "get_hierarchy_raw"): Allow(_dto_ledger),
        (478, "get_hierarchy_raw"): Allow(_dto_ledger),
        (503, "dto_class"): Allow(_dto_ledger),
        (521, "TaskDTO"): Allow(_dto_ledger),
        (522, "TaskDTO"): Allow(_dto_ledger),
        (524, "EventDTO"): Allow(_dto_ledger),
        (525, "EventDTO"): Allow(_dto_ledger),
        (536, "EntityDTO"): Allow(_dto_ledger),
        (537, "CurriculumDTO"): Allow(_dto_ledger),
        (537, "UserOwnedDTO"): Allow(_dto_ledger),
        (538, "domain_to_dto"): Allow(_dto_ledger),
        (538, "dto_from_dict"): Allow(_dto_ledger),
        (538, "dto_helpers"): Allow(_dto_ledger),
        (538, "dto_to_dict"): Allow(_dto_ledger),
        (539, "dto_from_dict"): Allow(_dto_ledger),
        (540, "dto_converters"): Allow(_dto_ledger),
        (541, "ConversionOperations"): Allow(_dto_ledger),
        (542, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (542, "ConversionOperations"): Allow(_dto_ledger),
        (545, "dto_class"): Allow(_dto_ledger),
        (551, "conversion_protocols"): Allow(_dto_ledger),
        (551, "dto_class"): Allow(_dto_ledger),
        (553, "ConversionOperations"): Allow(_dto_ledger),
        (553, "dto_class"): Allow(_dto_ledger),
        (554, "DTOProtocol"): Allow(_dto_ledger),
        (554, "Entity.from_dto"): Allow(_dto_ledger),
        (554, "_from_dto"): Allow(_dto_ledger),
        (561, "dto_class"): Allow(_dto_ledger, hits=3),
        (562, "dto_class"): Allow(_dto_ledger),
        (566, "_ensure_configured_for_search"): Allow(_dto_ledger),
        (567, "_ensure_conversion_classes"): Allow(_dto_ledger),
        (567, "dto_class"): Allow(_dto_ledger),
        (569, "dto_class"): Allow(_dto_ledger),
        (571, "dto_class"): Allow(_dto_ledger),
        (572, "DomainModelClassProtocol"): Allow(_dto_ledger),
        (573, "DTOProtocol"): Allow(_dto_ledger),
        (591, "dto_from_dict"): Allow(_dto_ledger),
        (604, "dto_from_dict"): Allow(_dto_ledger),
        (611, "DTOProtocol"): Allow(_dto_ledger),
        (618, "dto_class"): Allow(_dto_ledger, hits=2),
        (619, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (619, "ConversionOperations"): Allow(_dto_ledger),
        (619, "DTOProtocol"): Allow(_dto_ledger),
        (620, "dto_class"): Allow(_dto_ledger),
        (622, "dto_class"): Allow(_dto_ledger),
        (624, "dto_class"): Allow(_dto_ledger, hits=2),
        (627, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (627, "ConversionOperations"): Allow(_dto_ledger),
        (627, "dto_class"): Allow(_dto_ledger),
        (629, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (630, "TaskDTO"): Allow(_dto_ledger),
        (630, "dto_class"): Allow(_dto_ledger),
        (631, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (632, "ConversionOperations"): Allow(_dto_ledger),
        (633, "dto_class"): Allow(_dto_ledger),
        (635, "dto_class"): Allow(_dto_ledger, hits=2),
        (644, "DTOProtocol"): Allow(_dto_ledger),
        (644, "dto_class"): Allow(_dto_ledger),
        (649, "_from_dto"): Allow(_dto_ledger),
        (650, "conversion_protocols"): Allow(_dto_ledger),
        (654, "_from_dto"): Allow(_dto_ledger),
        (658, "dto_from_dict"): Allow(_dto_ledger),
        (662, "GoalDTO"): Allow(_dto_ledger),
        (662, "HabitDTO"): Allow(_dto_ledger),
        (663, "ChoiceDTO"): Allow(_dto_ledger),
        (664, "TaskDTO"): Allow(_dto_ledger),
        (666, "KnowledgeUnitDTO"): Allow(_dto_ledger),
        (667, "GroupDTO"): Allow(_dto_ledger),
        (667, "conversion_protocols"): Allow(_dto_ledger),
        (667, "group_dto_to_pure"): Allow(_dto_ledger),
        (667, "group_pure_to_dto"): Allow(_dto_ledger),
        (668, "DTOConvertible"): Allow(_dto_ledger),
        (668, "DomainModelConvertible"): Allow(_dto_ledger),
        (669, "ensure_list_field"): Allow(_dto_ledger),
        (669, "jsonable_to_offset"): Allow(_dto_ledger),
        (669, "parse_time_field"): Allow(_dto_ledger),
        (670, "convert_dates_to_iso"): Allow(_dto_ledger),
        (670, "convert_datetimes_to_iso"): Allow(_dto_ledger),
        (670, "read_json_text"): Allow(_dto_ledger),
        (671, "from_interaction_dto"): Allow(_dto_ledger),
        (674, "AnalyticsSummaryDTO"): Allow(_dto_ledger),
        (675, "dto_from_dict"): Allow(_dto_ledger),
        (675, "enum_fields_for"): Allow(_dto_ledger),
        (676, "dto_helpers"): Allow(_dto_ledger),
        (677, "domain_to_dto"): Allow(_dto_ledger),
        (677, "parse_enum_field"): Allow(_dto_ledger),
        (679, "UserDTO"): Allow(_dto_ledger),
        (679, "dto_helpers"): Allow(_dto_ledger),
        (682, "dto_helpers"): Allow(_dto_ledger),
        (685, "dto_helpers"): Allow(_dto_ledger),
        (690, "UserDTO"): Allow(_dto_ledger),
        (690, "UserPreferencesDTO"): Allow(_dto_ledger),
        (691, "AskesisCreateDTO"): Allow(_dto_ledger),
        (691, "AskesisDTO"): Allow(_dto_ledger),
        (691, "AskesisUpdateDTO"): Allow(_dto_ledger),
        (691, "PrincipleReflectionDTO"): Allow(_dto_ledger),
        (692, "AnalyticsSummaryDTO"): Allow(_dto_ledger),
        (692, "HabitCompletionDTO"): Allow(_dto_ledger),
        (692, "SearchResultDTO"): Allow(_dto_ledger),
        (692, "dto_helpers"): Allow(_dto_ledger),
        (693, "askesis_converters"): Allow(_dto_ledger),
        (693, "domain_to_dto"): Allow(_dto_ledger),
        (693, "dto_from_dict"): Allow(_dto_ledger),
        (693, "dto_to_dict"): Allow(_dto_ledger),
        (693, "search_models"): Allow(_dto_ledger),
        (694, "ensure_dict_field"): Allow(_dto_ledger),
        (694, "parse_date_field"): Allow(_dto_ledger),
        (694, "parse_datetime_fields"): Allow(_dto_ledger),
        (694, "parse_enum_field"): Allow(_dto_ledger),
        (695, "convert_enums_to_values"): Allow(_dto_ledger),
        (695, "dto_to_summary"): Allow(_dto_ledger),
        (695, "enum_fields_for"): Allow(_dto_ledger),
        (695, "summary_to_dto"): Allow(_dto_ledger),
        (696, "askesis_create_request_to_dto"): Allow(_dto_ledger),
        (696, "askesis_update_request_to_dto"): Allow(_dto_ledger),
        (697, "askesis_update_changes"): Allow(_dto_ledger),
        (697, "create_askesis_dto_from_create_dto"): Allow(_dto_ledger),
        (697, "parse_datetime_field"): Allow(_dto_ledger),
        (703, "include_properties"): Allow(_dto_ledger),
        (707, "HierarchyContextRaw"): Allow(_dto_ledger),
        (707, "get_batch_cross_domain_context"): Allow(_dto_ledger),
        (708, "_insight_from_node"): Allow(_dto_ledger),
        (708, "get_hierarchy_raw"): Allow(_dto_ledger),
        (711, "EVENT_SOURCE_FIELDS"): Allow(_dto_ledger),
        (711, "read_entity_fields"): Allow(_dto_ledger),
        (712, "EVENT_SOURCE_FIELDS"): Allow(_dto_ledger),
        (712, "REOPEN_EVENT_SOURCE_FIELDS"): Allow(_dto_ledger),
        (712, "_as_date"): Allow(_dto_ledger),
        (712, "_to_native"): Allow(_dto_ledger),
        (713, "_as_datetime"): Allow(_dto_ledger),
        (713, "_is_working_status"): Allow(_dto_ledger),
        (713, "_stamp_of"): Allow(_dto_ledger),
        (714, "_as_datetime"): Allow(_dto_ledger),
        (715, "_as_date"): Allow(_dto_ledger),
        (718, "_rows_with_submitter"): Allow(_dto_ledger),
        (719, "get_submissions_for_template_for_teacher"): Allow(_dto_ledger),
        (723, "get_dict_score"): Allow(_dto_ledger),
        (724, "get_entity_type_value"): Allow(_dto_ledger),
        (725, "_match_reason"): Allow(_dto_ledger),
        (746, "conversion_helpers_mixin"): Allow(_dto_ledger),
        (752, "TaskDTO"): Allow(_dto_ledger),
        (771, "dto_from_dict"): Allow(_dto_ledger),
        (772, "dto_from_dict"): Allow(_dto_ledger),
        (773, "dto_from_dict"): Allow(_dto_ledger),
        (788, "get_hierarchy_raw"): Allow(_dto_ledger),
        (791, "HierarchyContextRaw"): Allow(_dto_ledger),
        (793, "HierarchyContextRaw"): Allow(_dto_ledger),
        (794, "HierarchyContextRaw"): Allow(_dto_ledger),
        (864, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (864, "ConversionOperations"): Allow(_dto_ledger),
        (865, "ConversionOperations"): Allow(_dto_ledger),
        (891, "EntityDTO"): Allow(_dto_ledger),
        (918, "EntityDTO"): Allow(_dto_ledger),
        (940, "PathStepDTO"): Allow(_dto_ledger),
        (941, "TaskDTO"): Allow(_dto_ledger),
        (942, "dto_converters"): Allow(_dto_ledger),
        (956, "dto_converters"): Allow(_dto_ledger),
        (1092, "TaskDTO"): Allow(_dto_ledger),
        (1093, "EventDTO"): Allow(_dto_ledger, hits=2),
        (1100, "EventDTO"): Allow(_dto_ledger),
        (1100, "TaskDTO"): Allow(_dto_ledger),
        (1104, "EventDTO"): Allow(_dto_ledger),
        (1104, "TaskDTO"): Allow(_dto_ledger),
        (1105, "dto_class"): Allow(_dto_ledger),
        (1110, "TaskDTO"): Allow(_dto_ledger),
        (1113, "TaskDTO"): Allow(_dto_ledger),
        (1147, "KnowledgeUnitDTO"): Allow(_dto_ledger),
        (1148, "dto_class"): Allow(_dto_ledger, hits=2),
        (1149, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (1149, "ConversionOperations"): Allow(_dto_ledger),
        (1149, "DTOProtocol"): Allow(_dto_ledger),
        (1158, "DTOProtocol"): Allow(_dto_ledger),
        (1158, "dto_class"): Allow(_dto_ledger),
        (1159, "dto_helpers"): Allow(_dto_ledger),
        (1160, "domain_to_dto"): Allow(_dto_ledger),
        (1160, "dto_class"): Allow(_dto_ledger),
        (1170, "dto_class"): Allow(_dto_ledger),
        (1175, "_ensure_configured_for_search"): Allow(_dto_ledger),
        (1176, "_ensure_conversion_classes"): Allow(_dto_ledger),
        (1183, "_from_dto"): Allow(_dto_ledger),
        (1203, "CurriculumDTO"): Allow(_dto_ledger),
        (1230, "dto_from_dict"): Allow(_dto_ledger),
        (1230, "dto_to_dict"): Allow(_dto_ledger),
        (1233, "jsonable_to_offset"): Allow(_dto_ledger),
        (1234, "convert_dates_to_iso"): Allow(_dto_ledger),
        (1237, "from_interaction_dto"): Allow(_dto_ledger),
        (1240, "_from_dto"): Allow(_dto_ledger),
        (1243, "jsonable_to_offset"): Allow(_dto_ledger),
        (1245, "domain_to_dto"): Allow(_dto_ledger),
        (1245, "dto_helpers"): Allow(_dto_ledger),
        (1246, "dto_from_dict"): Allow(_dto_ledger),
        (1246, "parse_datetime_field"): Allow(_dto_ledger),
        (1247, "dto_to_dict"): Allow(_dto_ledger),
        (1277, "SearchResultDTO"): Allow(_dto_ledger),
        (1277, "search_models"): Allow(_dto_ledger),
        (1279, "PrincipleReflectionDTO"): Allow(_dto_ledger),
        (1279, "enum_fields_for"): Allow(_dto_ledger),
        (1283, "HabitCompletionDTO"): Allow(_dto_ledger),
        (1285, "AnalyticsSummaryDTO"): Allow(_dto_ledger),
        (1285, "dto_to_summary"): Allow(_dto_ledger),
        (1288, "AskesisCreateDTO"): Allow(_dto_ledger),
        (1288, "AskesisDTO"): Allow(_dto_ledger),
        (1288, "AskesisUpdateDTO"): Allow(_dto_ledger),
        (1288, "askesis_converters"): Allow(_dto_ledger),
        (1298, "PrincipleReflectionDTO"): Allow(_dto_ledger),
        (1298, "SearchResultDTO"): Allow(_dto_ledger),
        (1298, "UserDTO"): Allow(_dto_ledger),
        (1298, "UserPreferencesDTO"): Allow(_dto_ledger),
        (1300, "dto_helpers"): Allow(_dto_ledger),
        (1301, "parse_datetime_field"): Allow(_dto_ledger),
        (1309, "parse_datetime_field"): Allow(_dto_ledger),
        (1313, "dto_helpers"): Allow(_dto_ledger),
        (1314, "HabitCompletionDTO"): Allow(_dto_ledger),
        (1314, "UserDTO"): Allow(_dto_ledger),
        (1321, "parse_enum_field"): Allow(_dto_ledger),
        (1326, "UserDTO"): Allow(_dto_ledger),
        (1329, "dto_to_dict"): Allow(_dto_ledger),
        (1329, "enum_fields_for"): Allow(_dto_ledger),
        (1377, "parse_datetime_field"): Allow(_dto_ledger),
        (1396, "include_properties"): Allow(_dto_ledger),
        (1408, "read_entity_fields"): Allow(_dto_ledger),
        (1409, "_as_date"): Allow(_dto_ledger),
        (1409, "_as_datetime"): Allow(_dto_ledger),
        (1411, "include_properties"): Allow(_dto_ledger),
        (1412, "get_batch_cross_domain_context"): Allow(_dto_ledger),
        (1413, "get_hierarchy_raw"): Allow(_dto_ledger),
        (1460, "_insight_from_node"): Allow(_dto_ledger),
        (1462, "include_properties"): Allow(_dto_ledger),
        (1463, "get_batch_cross_domain_context"): Allow(_dto_ledger),
        (1464, "HierarchyContextRaw"): Allow(_dto_ledger),
        (1464, "get_hierarchy_raw"): Allow(_dto_ledger),
        (1467, "get_batch_cross_domain_context"): Allow(_dto_ledger),
        (1469, "get_hierarchy_raw"): Allow(_dto_ledger),
        (1472, "include_properties"): Allow(_dto_ledger),
        (1540, "EVENT_SOURCE_FIELDS"): Allow(_dto_ledger),
        (1540, "read_entity_fields"): Allow(_dto_ledger),
        (1541, "EVENT_SOURCE_FIELDS"): Allow(_dto_ledger),
        (1541, "REOPEN_EVENT_SOURCE_FIELDS"): Allow(_dto_ledger),
        (1541, "_as_date"): Allow(_dto_ledger),
        (1541, "_as_datetime"): Allow(_dto_ledger),
        (1541, "_to_native"): Allow(_dto_ledger),
        (1542, "_is_working_status"): Allow(_dto_ledger),
        (1738, "_rows_with_submitter"): Allow(_dto_ledger),
        (1953, "get_dict_score"): Allow(_dto_ledger),
        (1954, "get_entity_type_value"): Allow(_dto_ledger),
        (1956, "_match_reason"): Allow(_dto_ledger),
        (2075, "ConversionOperations"): Allow(_dto_ledger),
        (2081, "DTOProtocol"): Allow(_dto_ledger),
        (2081, "dto_converters"): Allow(_dto_ledger),
        (2088, "ConversionHelpersMixin"): Allow(_dto_ledger),
        (2088, "DTOProtocol"): Allow(_dto_ledger),
        (2088, "KnowledgeUnitDTO"): Allow(_dto_ledger),
        (2088, "dto_class"): Allow(_dto_ledger, hits=2),
        (2089, "ConversionOperations"): Allow(_dto_ledger),
        (2090, "dto_helpers"): Allow(_dto_ledger),
        (2093, "GroupDTO"): Allow(_dto_ledger),
        (2093, "KnowledgeUnitDTO"): Allow(_dto_ledger),
        (2093, "_from_dto"): Allow(_dto_ledger),
        (2093, "from_interaction_dto"): Allow(_dto_ledger),
        (2094, "DTOConvertible"): Allow(_dto_ledger),
        (2094, "DomainModelConvertible"): Allow(_dto_ledger),
        (2094, "conversion_protocols"): Allow(_dto_ledger),
        (2094, "group_pure_to_dto"): Allow(_dto_ledger),
        (2095, "group_dto_to_pure"): Allow(_dto_ledger),
        (2096, "dto_from_dict"): Allow(_dto_ledger),
        (2097, "dto_to_dict"): Allow(_dto_ledger),
        (2099, "askesis_converters"): Allow(_dto_ledger),
        (2099, "search_models"): Allow(_dto_ledger),
        (2100, "dto_helpers"): Allow(_dto_ledger),
        (2101, "dto_helpers"): Allow(_dto_ledger),
        (2101, "dto_to_summary"): Allow(_dto_ledger),
        (2102, "enum_fields_for"): Allow(_dto_ledger),
        (2102, "summary_to_dto"): Allow(_dto_ledger),
        (2105, "EntityDTO"): Allow(_dto_ledger),
        (2105, "_from_dto"): Allow(_dto_ledger),
        (2105, "dto_from_dict"): Allow(_dto_ledger),
        (2117, "EntityDTO"): Allow(_dto_ledger),
        (2135, "get_hierarchy_raw"): Allow(_dto_ledger),
        (2136, "get_hierarchy_raw"): Allow(_dto_ledger),
        (2137, "get_hierarchy_raw"): Allow(_dto_ledger),
        (2153, "TaskDTO"): Allow(_dto_ledger),
        (2199, "EventDTO"): Allow(_dto_ledger),
        (2200, "ActivityReportDTO"): Allow(_dto_ledger),
        (2201, "EntityDTO"): Allow(_dto_ledger),
        (2202, "PathStepDTO"): Allow(_dto_ledger),
        (2203, "ResourceDTO"): Allow(_dto_ledger),
        (2218, "include_properties"): Allow(_dto_ledger),
        (2232, "get_batch_cross_domain_context"): Allow(_dto_ledger),
        (2239, "read_entity_fields"): Allow(_dto_ledger),
        (2247, "get_hierarchy_raw"): Allow(_dto_ledger),
        (2248, "HierarchyContextRaw"): Allow(_dto_ledger),
        (2255, "_insight_from_node"): Allow(_dto_ledger),
    },
}


def _allowed_count(rel_path: str, lineno: int, identifier: str) -> int:
    """How many hits at (``lineno``, ``identifier``) in ``rel_path`` are audited-intentional.

    0 when the occurrence is not allowlisted. The scanner suppresses only this many hits
    at the anchor and reports the rest. ``rel_path`` is the forward-slash path relative to
    ROOT (matches the ALLOWED_OCCURRENCES keys and the display path used elsewhere).
    """
    entry = ALLOWED_OCCURRENCES.get(rel_path, {}).get((lineno, identifier))
    return entry.hits if entry else 0


def get_scan_targets() -> list[Path]:
    """Collect all .md files from SCAN_DIRS, minus SKIP_FILES."""
    result: list[Path] = []
    for target in SCAN_DIRS:
        if target.is_file() and target.suffix == ".md":
            result.append(target)
        elif target.is_dir():
            result.extend(sorted(target.rglob("*.md")))
    return [p for p in result if p not in SKIP_FILES]


def extract_code_segments(content: str) -> list[tuple[int, str]]:
    """
    Extract fenced code blocks and inline backtick spans.

    Returns list of (first_line_no, segment_text), ordered by position. ``segment_text``
    for a fenced block is its content lines joined by newlines, so a caller walking those
    lines gets true file coordinates from ``first_line_no + index``.

    Fence boundaries come from ``markdown_fences``, the CommonMark-backed walker shared
    with ``dead_doc_links.py``. The hand-written scanner this replaced closed a block on
    any line starting with the opener's first three characters, so ANY inner fence ended
    the outer one.

    The shape that matters is not the 4-backtick wrapper it is easiest to picture — there
    are none in this tree — but an equal-length inner fence carrying an info string: a
    ```` ```yaml ```` sample nested inside a ```` ```markdown ```` block.
    Closing there did not merely truncate one block, it INVERTED the fence state for the
    rest of the document: code read as prose and prose read as code, 153 lines of prose
    scanned as code across three files.

    Two coordinate rules, both load-bearing and both previously wrong for fences:

      * A block is keyed by its first CONTENT line, not its opening delimiter. Keying by
        the delimiter reported every fenced hit one line early — 47 of 121 findings on the
        live tree at the time of the fix.
      * Delimiter lines belong to neither pass. They are not block content, and scanning
        them as prose would read an info string (```` ```KuType ````) as an inline span.

    Empty fences yield no segment — there is nothing to scan — but still suppress the
    inline pass across their span.
    """
    results: list[tuple[int, str]] = []
    fenced_lines: set[int] = set()

    for block in iter_code_fence_blocks(content):
        first, last = block.span
        fenced_lines.update(range(first, last + 1))
        if block.lines:
            results.append((block.lines[0][0], "\n".join(text for _n, text in block.lines)))

    # Inline backtick spans, only on lines no fence has claimed.
    for i, line in enumerate(content.splitlines(), 1):
        if i in fenced_lines:
            continue
        results.extend((i, match.group(1)) for match in re.finditer(r"`([^`\n]+)`", line))

    return sorted(results)


def scan_file(md_file: Path) -> list[tuple[int, str, str, str]]:
    """
    Scan one .md file for stale names inside code blocks.

    Returns list of (line_no, old_identifier, replacement, kind)
    where kind is "renamed" or "deleted". One tuple is emitted per MATCH, not per line:
    a line naming an identifier twice (``KuType = KuType`` in a fenced block, or two inline
    ```KuType``` spans) yields two tuples. Counting every match — via ``finditer``,
    not ``search`` — is what lets ALLOWED_OCCURRENCES pin a truthful per-line hit count, so a
    newly-added repeat on an already-allowed line is not silently absorbed (Codex, PR #988).
    """
    try:
        content = md_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    issues: list[tuple[int, str, str, str]] = []
    segments = extract_code_segments(content)

    for first_line, segment in segments:
        seg_lines = segment.splitlines() if "\n" in segment else [segment]

        # A block's content lines are contiguous, so the offset within the segment is
        # the offset within the file. This is only true because `extract_code_segments`
        # keys blocks by their first content line rather than their opening delimiter.
        for j, seg_line in enumerate(seg_lines):
            lineno = first_line + j

            for old, new in RENAMED.items():
                issues.extend(
                    (lineno, old, new, "renamed")
                    for _match in _RENAMED_PATTERNS[old].finditer(seg_line)
                )

            for deleted, reason in DELETED.items():
                issues.extend(
                    (lineno, deleted, reason, "deleted")
                    for _match in _DELETED_PATTERNS[deleted].finditer(seg_line)
                )

    return issues


def _sort_stale_name_issues(record: tuple[Path, int, str, str, str]) -> tuple[str, int]:
    """Sort stale name issues by source path then line number."""
    source, lineno, _, _, _ = record
    return str(source), lineno


def print_tables() -> None:
    """Print the full RENAMED and DELETED tables."""
    print(f"\n{Colors.BOLD}RENAMED identifiers ({len(RENAMED)}):{Colors.RESET}")
    for old, new in sorted(RENAMED.items()):
        print(f"  {Colors.RED}{old}{Colors.RESET} → {Colors.GREEN}{new}{Colors.RESET}")

    print(f"\n{Colors.BOLD}DELETED identifiers ({len(DELETED)}):{Colors.RESET}")
    for ident, reason in sorted(DELETED.items()):
        print(f"  {Colors.RED}{ident}{Colors.RESET}")
        print(f"      {Colors.CYAN}{reason}{Colors.RESET}")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Scan docs for deprecated/renamed/deleted identifiers in code blocks"
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Show each hit as found")
    parser.add_argument(
        "--list", "-l", action="store_true", help="Print the full RENAMED/DELETED tables and exit"
    )
    args = parser.parse_args()

    if args.list:
        print_tables()
        return 0

    print(f"{Colors.BOLD}Stale Name Scanner{Colors.RESET}")
    print("=" * 60)
    print(f"Rules: {len(RENAMED)} renamed identifiers, {len(DELETED)} deleted identifiers\n")

    md_files = get_scan_targets()
    print(f"Scanning {len(md_files)} Markdown files (code blocks only)...\n")

    all_issues: list[tuple[Path, int, str, str, str]] = []
    # Per-anchor suppression tally: an allowlisted (file, line, identifier) absorbs only
    # its audited COUNT of hits; a surplus hit on the same line is still reported.
    suppressed: Counter[tuple[str, int, str]] = Counter()

    for md_file in md_files:
        issues = scan_file(md_file)
        rel = md_file.relative_to(ROOT)
        for lineno, old, new, kind in issues:
            anchor = (str(rel), lineno, old)
            if suppressed[anchor] < _allowed_count(*anchor):
                suppressed[anchor] += 1  # audited intentional mention — see ALLOWED_OCCURRENCES
                continue
            all_issues.append((rel, lineno, old, new, kind))
            if args.verbose:
                print(f"  [{kind}] {rel}:{lineno}  {old}")

    if all_issues:
        print(
            f"{Colors.RED}{Colors.BOLD}Stale Names — {len(all_issues)} violations:{Colors.RESET}\n"
        )

        current_file = None
        for source, lineno, old, new, kind in sorted(all_issues, key=_sort_stale_name_issues):
            if source != current_file:
                print(f"\n  {Colors.BOLD}{source}{Colors.RESET}")
                current_file = source

            if kind == "renamed":
                print(
                    f"    {Colors.YELLOW}L{lineno:4d}{Colors.RESET}  {Colors.RED}{old}{Colors.RESET} → {Colors.GREEN}{new}{Colors.RESET}"
                )
            else:  # deleted
                print(
                    f"    {Colors.YELLOW}L{lineno:4d}{Colors.RESET}  {Colors.RED}[DELETED]{Colors.RESET} {Colors.RED}{old}{Colors.RESET}"
                )
                print(f"               {Colors.CYAN}reason: {new}{Colors.RESET}")

        print(f"\n{Colors.YELLOW}Total: {len(all_issues)} stale references{Colors.RESET}")
        print(
            f"\n{Colors.CYAN}Tip: Run with --list to see all tracked renamed/deleted identifiers{Colors.RESET}"
        )
        return 1
    else:
        print(f"{Colors.GREEN}✓ No stale names found{Colors.RESET}")
        return 0


if __name__ == "__main__":
    sys.exit(main())

# ── Archive of resolved renames ───────────────────────────────────────────────
# Once a rename has been fully applied to ALL code and docs and verified by this
# script reporting zero violations, move it here so it doesn't clutter the active
# RENAMED dict but is preserved for historical reference.
#
# (none yet — script introduced 2026-03-03)
