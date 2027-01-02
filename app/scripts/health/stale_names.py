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

  * ``ALLOWED_OCCURRENCES`` — a counted set of hits for one identifier on one line of
    one otherwise-scanned doc, keyed by the line's text. The surgical tier: an ADR
    before/after table, a searchable import string, a frozen snippet inside a maintained
    migration guide. Anchored on the line's text AND a count, so a new stale mention (on
    another line, or an extra hit on the allowed one) is still reported, and a line
    inserted or deleted elsewhere in the doc changes nothing.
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
    # The domains outside the Entity hierarchy are named for what they are outside of.
    "NonKuDomain": "NonEntityDomain",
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

    ``hits`` is how many raw hits the identifier legitimately has on the lines of the doc
    that read as the entry's line text — almost always 1, but more when one line names the
    identifier twice (two inline-code spans) or when the doc holds identical lines (a
    repeated snippet). The scanner suppresses only ``hits`` of them and reports any
    surplus, and the audit pins ``hits`` to the real number — so a newly added mention on
    such a line, or a further identical line, is both reported by the scanner AND fails
    the audit, instead of riding along under the grant. Not named ``count``: that field
    would shadow the inherited ``tuple.count`` method.
    """

    why: str
    hits: int = 1


# ── Occurrence-level allowlist (audited, anchored by line text, count-pinned) ──
# {relative_path: {line_text: {old_identifier: Allow(why, hits=1)}}} — exempts a fixed
# number of hits of one identifier on ONE line of one maintained doc. ``line_text`` is
# the doc's line as written, stripped of indentation and trailing space (``_line_texts``)
# — not its number, so a line inserted or deleted elsewhere in the doc moves nothing,
# while an edit to the allowed line itself orphans the entry. Every other line, every
# other identifier, and any hit beyond ``hits`` stays scanned: a genuinely stale mention
# of an already-allowed identifier is still reported whether it lands on another line or
# as an extra hit on the allowed one (a bare (file, identifier) key would suppress both
# silently and the audit would stay green). Identical lines share one entry, and
# ``hits`` counts the identifier over all of them, so a further identical line is
# reported. ``--verbose`` prints, for each line text with a reported hit, the whole entry
# for that text, to paste in place of its present one (``_allow_entry``).
#
# Use it for a doc that is otherwise current but MUST name a retired identifier at a
# specific place — an ADR's before/after table, TROUBLESHOOTING's verbatim
# import-error strings users search for, a doc that demonstrates this scanner, or a
# frozen before/after snippet inside a still-maintained migration guide.
#
# Every entry is audited (tests/unit/scripts/test_stale_names_allowed_occurrences.py):
# the file must be a live scan target, each (line text, identifier) must raw-match on the
# doc's lines with that text EXACTLY ``hits`` times (an edited line, a wrong count, or a
# dead entry is a finding, SKUEL026-style — and forces the entry to be re-verified), and
# each must carry a rationale.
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

ALLOWED_OCCURRENCES: dict[str, dict[str, dict[str, Allow]]] = {
    "docs/TROUBLESHOOTING.md": {
        "**Symptom**: `ImportError: cannot import name 'X' from 'ui.daisy_components'` or `ModuleNotFoundError: No module named 'ui.daisy_components'`": {
            "daisy_components": Allow(_trouble, hits=2)
        },
        "**Cause**: the former `daisy_components.py` UI module was decomposed into 8 focused modules (March 2026). Standard HTML/FastHTML primitives (`H1`, `Div`, `Span`, etc.) were never part of SKUEL's wrappers.": {
            "daisy_components": Allow(_trouble)
        },
        "from ui.daisy_components import Button, ButtonT, Card, Progress": {
            "daisy_components": Allow(_trouble),
            "from ui.daisy_components import": Allow(_trouble),
        },
    },
    "docs/architecture/ASKESIS_ARCHITECTURE.md": {
        "| **March 2026** | `entities_rich` unification: `active_task_rich`, `active_goal_rich`, etc. → single `entities_rich` dict; `activity_rich` removed |": {
            "activity_rich": Allow(_askesis_arch)
        },
        "| **March 2026** | `ActivityDataReader` absorbed into `UserContext.build_rich()` — no longer a separate service |": {
            "ActivityDataReader": Allow(_askesis_arch)
        },
        "| **March 2026** | `ActivityReviewService` split into `ActivityReportService` + `ReviewQueueService` |": {
            "ActivityReviewService": Allow(_askesis_arch)
        },
    },
    "docs/architecture/ENTITY_TYPE_ARCHITECTURE.md": {
        "`ProcessorType` was a single enum doing two jobs: classifying how a submission was processed AND labeling who generated a report. ADR-054 splits those into two purpose-built enums.": {
            "ProcessorType": Allow(_entity_arch)
        },
        "`ProcessorType` has been removed from the codebase. Legacy aliases ensure old serialized data continues to read: the ingestion alias map redirects legacy string values onto the new enums.": {
            "ProcessorType": Allow(_entity_arch)
        },
    },
    "docs/decisions/ADR-023-curriculum-baseservice-migration.md": {
        "_supports_user_progress: bool = False": {
            "supports_user_progress": Allow(_adr023_progress)
        },
        "_supports_user_progress = True": {
            "supports_user_progress": Allow(_adr023_progress, hits=2)
        },
        "_supports_user_progress: bool = True  # Enable mastery tracking": {
            "supports_user_progress": Allow(_adr023_progress)
        },
        "_dto_class = PathStepDTO": {
            "PathStepDTO": Allow(_dto_adr_record),
            "dto_class": Allow(_dto_adr_record),
        },
    },
    "docs/decisions/ADR-028-ku-moc-unified-relationship-migration.md": {
        "**Decision:** Keep `KuGraphService` and `KuSemanticService` as specialized services.": {
            "KuGraphService": Allow(_adr028_phases)
        },
        "- `KuGraphService`: Prerequisite chains, learning recommendations, hub scores, readiness calculations": {
            "KuGraphService": Allow(_adr028_phases)
        },
        "decision wired. Deleted with `KuType.MOC`: MOC is emergent identity (any Entity with": {
            "KuType": Allow(_adr028)
        },
    },
    "docs/decisions/ADR-035-tier-selection-guidelines.md": {
        "class ExpenseCreateRequest(CreateRequestBase):": {"ExpenseCreateRequest": Allow(_adr035)},
        "class ExpenseDTO:": {"ExpenseDTO": Allow(_adr035)},
        "class TaskDTO:": {"TaskDTO": Allow(_dto_adr035)},
    },
    "docs/decisions/ADR-040-teacher-exercise-workflow.md": {
        "- `ProcessorType.HUMAN` — exists, no implementation": {"ProcessorType": Allow(_adr040)},
        "- `Visibility.TEAM` — exists, unused": {"Visibility.TEAM": Allow(_adr088_2a)},
        "- `SubmissionsSharingService` — sharing infrastructure works, but only for post-completion manual sharing": {
            "SubmissionsSharingService": Allow(_adr040)
        },
        "- ~~`processor_type: ProcessorType` — LLM, HUMAN, or HYBRID~~ — **never implemented; withdrawn 2026-07-28**": {
            "ProcessorType": Allow(_adr040)
        },
        "> `ProcessorType` enum it named no longer exists (ADR-054 split it into": {
            "ProcessorType": Allow(_adr040)
        },
    },
    "docs/decisions/ADR-041-unified-ku-model.md": {
        "**Everything is a Ku.** All entity type types are stored as unified `Ku` nodes in Neo4j, discriminated by `KuType`. One model (`Ku`), one DTO (`KuDTO`), one status enum (`KuStatus`).": {
            "KuStatus": Allow(_adr041),
            "KuType": Allow(_adr041),
            "KuDTO": Allow(_dto_adr041),
        },
        "- `ActivityStatus` (11 values) → `KuStatus` (14 values)": {"KuStatus": Allow(_adr041)},
        "- `GoalStatus` (7 values) → `KuStatus` (14 values)": {"KuStatus": Allow(_adr041)},
        '- `ActivityStatus.IN_PROGRESS` ("in_progress") → `KuStatus.ACTIVE` ("active")': {
            "KuStatus": Allow(_adr041)
        },
        '- `GoalStatus.ACHIEVED` ("achieved") → `KuStatus.COMPLETED` ("completed")': {
            "KuStatus": Allow(_adr041)
        },
        '- `GoalStatus.PLANNED` ("planned") → `KuStatus.DRAFT` ("draft")': {
            "KuStatus": Allow(_adr041)
        },
        "- **Type safety**: `KuType` discriminator + `KuStatus` with type-aware validation (`valid_statuses()`, `can_transition_to()`)": {
            "KuStatus": Allow(_adr041),
            "KuType": Allow(_adr041),
        },
        '- **No silent bugs**: Status values are consistent — `KuStatus.ACTIVE` is always `"active"`, not sometimes `"in_progress"`': {
            "KuStatus": Allow(_adr041)
        },
        "- 2 enum renames: `KuType` → `EntityType`, `KuStatus` → `EntityStatus` (still in `ku_enums.py`)": {
            "KuStatus": Allow(_adr041),
            "KuType": Allow(_adr041),
        },
        "EntityDTO (~18 fields)": {"EntityDTO": Allow(_dto_adr041)},
        "├── UserOwnedDTO(EntityDTO) +3 → TaskDTO, GoalDTO, HabitDTO, etc.": {
            "EntityDTO": Allow(_dto_adr041),
            "GoalDTO": Allow(_dto_adr041),
            "HabitDTO": Allow(_dto_adr041),
            "TaskDTO": Allow(_dto_adr041),
            "UserOwnedDTO": Allow(_dto_adr041),
        },
        "├── CurriculumDTO(EntityDTO) → PathStepDTO, LearningPathDTO, ExerciseDTO": {
            "CurriculumDTO": Allow(_dto_adr041),
            "EntityDTO": Allow(_dto_adr041),
            "ExerciseDTO": Allow(_dto_adr041),
            "LearningPathDTO": Allow(_dto_adr041),
            "PathStepDTO": Allow(_dto_adr041),
        },
        "└── ResourceDTO(EntityDTO)": {
            "EntityDTO": Allow(_dto_adr041),
            "ResourceDTO": Allow(_dto_adr041),
        },
        "now holds exactly `ku.py` and `__init__.py`. The DTOs this table named, `KuDTO`, the per-domain": {
            "KuDTO": Allow(_dto_adr041)
        },
        "DTOs and their `EntityDTO` / `UserOwnedDTO` bases, went with the DTO tier": {
            "EntityDTO": Allow(_dto_adr041),
            "UserOwnedDTO": Allow(_dto_adr041),
        },
    },
    "docs/decisions/ADR-042-privacy-as-first-class-citizen.md": {
        "`SHARES_WITH` and `SHARED_WITH_GROUP` management is extracted from `SubmissionsSharingService` into a `UnifiedSharingService` that any domain can call. Sharing is not owned by the submissions domain.": {
            "SubmissionsSharingService": Allow(_adr042)
        },
        "check_access(entity_uid, viewer_uid) → bool": {"check_access": Allow(_adr088_2b)},
        "- ℹ️ `SubmissionsSharingService` is absorbed into `UnifiedSharingService` — sharing logic centralised": {
            "SubmissionsSharingService": Allow(_adr042)
        },
        "- Existing: `core/services/submissions/submissions_sharing_service.py` → absorbed into UnifiedSharingService <!-- historical -->": {
            "submissions_sharing_service": Allow(_adr042)
        },
        # §8's sketch lists the access-list member the decision added; the ADR-088 PR 6b
        # note below it records its deletion (Your wall replaces it).
        "get_shared_with(entity_uid) → list[SharedWith]": {"get_shared_with(": Allow(_adr088_6b)},
    },
    "docs/decisions/ADR-043-intelligence-tier-toggle.md": {
        "4. **OpenAI** (`compose_services`): `OpenAIService`, `ExerciseReportService`, `JournalOutputService` — skipped in CORE": {
            "JournalOutputService": Allow(_adr043)
        },
    },
    "docs/decisions/ADR-051-user-interaction-contract.md": {
        "- `submissions_api.py` / `submissions_ui.py` — `user_service` wired in; `_get_learning_context(explicit_ps_uid=...)` helper prefers explicit `from_ps` param over UserContext heuristic": {
            "_get_learning_context": Allow(_adr051)
        },
        "- `core/models/interaction/interaction_dto.py` — `InteractionDTO(UserOwnedDTO)` <!-- historical -->": {
            "InteractionDTO": Allow(_dto_adr051),
            "UserOwnedDTO": Allow(_dto_adr051),
        },
    },
    "docs/decisions/ADR-054-user-entry-unified-submissions.md": {
        "`EntityType.EXERCISE_SUBMISSION`, `EntityType.JE_INPUT`, and": {
            "EntityType.EXERCISE_SUBMISSION": Allow(_adr054),
            "EntityType.JE_INPUT": Allow(_adr054),
        },
        "`EntityType.JE_OUTPUT` are deleted — the enum shrinks by 2 net (3 removed,": {
            "EntityType.JE_OUTPUT": Allow(_adr054)
        },
        "The existing `ProcessorType` enum (`LLM`/`HUMAN`/`HYBRID`/`AUTOMATIC`) was": {
            "ProcessorType": Allow(_adr054)
        },
        "Replaces `ProcessorType` for user-entry dispatch.": {"ProcessorType": Allow(_adr054)},
        "Absorbs the remaining meaning of `ProcessorType`.": {"ProcessorType": Allow(_adr054)},
        "`ProcessorType` is deleted. All callers migrate to `Pipeline` or": {
            "ProcessorType": Allow(_adr054)
        },
        "rejects the create request if it carries `share_with_groups`,": {
            "share_with_groups": Allow(_adr088_6a)
        },
        "`share_with_users`, `auto_share_to_exercise_groups=True`, or any": {
            "auto_share_to_exercise_groups": Allow(_adr088_6a),
            "share_with_users": Allow(_adr088_6a),
        },
        "`verify_teacher_authority()` collapses into `sharing_service.check_access()`.": {
            "check_access": Allow(_adr088_2b)
        },
        "- **`ProcessorType` is split into two semantically-correct enums.**": {
            "ProcessorType": Allow(_adr054)
        },
        "- New enums: `Pipeline` and `ReportSource` added; `ProcessorType` stays": {
            "ProcessorType": Allow(_adr054)
        },
        "- Delete `ProcessorType` enum (all callers now use `Pipeline` or": {
            "ProcessorType": Allow(_adr054)
        },
        "- **One type, as decided.** `EntityType.EXERCISE_SUBMISSION` / `JE_INPUT` /": {
            "EntityType.EXERCISE_SUBMISSION": Allow(_adr054)
        },
        "`ProcessorType` is gone. `ReportSource` carries four values incl. `HYBRID`.": {
            "ProcessorType": Allow(_adr054)
        },
    },
    "docs/Reviews/SYNC_UNIFICATION_REVIEW.md": {
        "### A3. `ingest_bundle` route skips the acting-user hint": {
            "ingest_bundle": Allow(_review_sync)
        },
        "- **Where:** `adapters/inbound/ingestion_api.py:461` — `unified_ingestion.ingest_bundle(path)`": {
            "ingest_bundle": Allow(_review_sync)
        },
    },
    "docs/decisions/ADR-014-unified-ingestion.md": {
        "| 2026-09-22 | Claude Code | Interface, consequences, endpoint table and example restated for one ingestion system: `ingest_bundle` / `BundleStats` and the `/api/ingest/*` doors are gone; the reconciler's routes are the HTTP surface (ADR-070 Decision 9, amended 2026-09-22) | 2.3 |": {
            "ingest_bundle": Allow(_adr014),
            "BundleStats": Allow(_adr014),
        },
    },
    "docs/decisions/ADR-038-content-sharing-model.md": {
        # The Service Layer amendment names the two methods that no longer exist.
        "> *Amended 2026-09-21: `get_shared_with_me_via_groups()` and `verify_shareable()` deleted —": {
            "get_shared_with_me_via_groups": Allow(_sharing_door),
            "verify_shareable": Allow(_sharing_door),
        },
        # The Service Layer list, the API Layer's "no successor" line and the Phase 4
        # record name the retired check.
        "- `check_access()` - Verify user can view entity (direct + group membership)": {
            "check_access": Allow(_adr088_2b)
        },
        "`set_visibility(PUBLIC)` and `check_access` honour PUBLIC, but nothing lists public entities.": {
            "check_access": Allow(_adr088_2b)
        },
        "- `check_access()` extended to traverse group membership": {
            "check_access": Allow(_adr088_2b)
        },
        # The Data Model Changes record lists the method the decision added; the
        # Service Layer's ADR-088 PR 2a note (above it) records its deletion.
        "- Added method: `can_view(user_uid, owner_uid, shared_uids) -> bool`": {
            "can_view": Allow(_adr088_2a)
        },
        # The Service Layer list names the access-list methods the decision added; the
        # API Layer's ADR-088 PR 6b note (below the list) records their deletion.
        "- `get_shared_with()` - List users with access": {"get_shared_with(": Allow(_adr088_6b)},
        "- `get_groups_shared_with()` - List groups an entity is shared with": {
            "get_groups_shared_with": Allow(_adr088_6b)
        },
        "- `get_user_entries_shared_with_group()` - A member's read of what is shared with one group (the": {
            "get_user_entries_shared_with_group": Allow(_adr088_6b)
        },
    },
    "docs/roadmap/request-models-no-door-reads.md": {
        # § How the list was read: the models read only through another unread one.
        "- 3 named only by something else unread: `FacetSetRequest` by `SearchQueryRequest`,": {
            "FacetSetRequest": Allow(_unread_models),
            "SearchQueryRequest": Allow(_unread_models),
        },
        "`UserPreferencesSchema` by `UserView` and `UserUpdateSchema`, `InvoiceUpdateRequest` by": {
            "UserPreferencesSchema": Allow(_unread_models)
        },
        # § Retired: one row per model, the ones a doc taught.
        "| `PauseHabitRequest` | `POST /api/habits/{uid}/status` with `paused` (`update_habit`, status-guarded). Its `reason` and `until_date` (auto-resume) had no reader |": {
            "PauseHabitRequest": Allow(_unread_models)
        },
        "| `ResumeHabitRequest` | the same door with `active` |": {
            "ResumeHabitRequest": Allow(_unread_models)
        },
        "| `HabitCompletionRequest` | `POST /api/habits/track` (`TrackHabitRequest`: date, a 1–5 value, notes) |": {
            "HabitCompletionRequest": Allow(_unread_models)
        },
        "| `HabitCompletionCreateRequest` | the same door |": {
            "HabitCompletionCreateRequest": Allow(_unread_models)
        },
        "| `SearchQueryRequest` | `POST /api/search/unified` (`SearchRequest`) |": {
            "SearchQueryRequest": Allow(_unread_models)
        },
        "| `FacetSetRequest` | `SearchRequest`'s facet fields; read only by `SearchQueryRequest` |": {
            "FacetSetRequest": Allow(_unread_models),
            "SearchQueryRequest": Allow(_unread_models),
        },
        "| `UserPreferencesSchema` | `POST /settings/save` (`UserPreferencesFormRequest`). No door edits `preferred_subjects` or `energy_pattern`; read only by `UserView` and `UserUpdateSchema`'s `preferences` field, which went with it (`UserUpdateSchema` is now `DisplayNameUpdateRequest`, one field) |": {
            "UserPreferencesSchema": Allow(_unread_models)
        },
    },
    "docs/roadmap/sharing-http-door.md": {
        # The per-method table's two DELETED rows and their backend twins.
        "| `verify_shareable` | 0 (3 test sites) | **DELETED** | A pure rule (`_check_shareable`, a staticmethod of status + entity type) behind a DB round-trip for inputs every caller already holds. Every mutation applies the rule inside `_verify_owned_and_shareable`; none of the six historical endpoints exposed a standalone check. Its backend twin `query_shareable_status` went with it. |": {
            "verify_shareable": Allow(_sharing_door),
            "query_shareable_status": Allow(_sharing_door),
        },
        "| `get_shared_with_me_via_groups` | 0 (0 test sites) | **DELETED** | A third group listing. Its shape would not have served the group half of `/profile/shared`: no sharer attribution, ordered by `entity.created_at` rather than the edge, owner excluded by property rather than the `:OWNS` edge. That half arrived in PR 6b as `query_shared_with_me` itself — one statement over both reach patterns, gated by the audience fragment, with a via-list — and the groups hub reads it narrowed by `via`; the per-group reader get_user_entries_shared_with_group (backend twin query_user_entries_shared_with_group) was deleted with that. Backend twin `query_shared_with_me_via_groups` went with it. |": {
            "get_shared_with_me_via_groups": Allow(_sharing_door),
            "query_shared_with_me_via_groups": Allow(_sharing_door),
        },
    },
    "docs/decisions/ADR-060-userctx-single-source-of-truth.md": {
        "signatures (`UnifiedRelationshipService.get_actionable_for_user`,": {
            "get_actionable_for_user": Allow(_adr060)
        },
        "`_identify_blocking_reasons`, `get_goal_aligned_for_user`,": {
            "get_goal_aligned_for_user": Allow(_adr060)
        },
    },
    "docs/decisions/ADR-066-typed-update-intents.md": {
        "fed it (`update_from`, `update_from_dict`) is deleted; an update is a `*UpdateIntent` or a": {
            "update_from": Allow(_adr066, hits=2)
        },
    },
    "docs/decisions/ADR-070-bidirectional-vault-bridge.md": {
        # Decision 9's two amendment paragraphs and their changelog rows — the decision
        # names what it retired.
        "**Amendment (2026-09-21, Mike's ruling — Ruling 1 made true in code).** Two more raw directory doors outlived the 2026-07-01 deletion: `POST /api/ingest/vault` (`vault_path` + `subdirs`) and `POST /api/ingest/domain/{domain_name}` (`source_path` + glob `pattern`, the domain name a label, not a filter). Both called `ingest_directory` directly over a caller-chosen sub-directory — the partial ingest that leaves deletions unreconciled, authored edges unretracted and 🆔 lines unretired — and neither had a consumer (the domain door's only poster, a list-page trigger, was never mounted and was deleted 2026-02-26; nothing ever posted to the vault door). Both are deleted, with `UnifiedIngestionService.ingest_vault`, the `ingest_directory(dry_run=True)` preview mode (`DryRunPreview`, `check_existing_entities`) that only the domain door reached, and the two result fragments only it rendered — and with `scripts/ingest_user_activities.py`, a 2026-03 one-off (hard-coded user, a `data/user_vaults/` input that no longer exists, raw `ingest_directory` twice plus a hand-written `OWNS` merge the bulk upsert has written itself since ADR-086). **The reconciler is now the one directory-ingest path and `VaultReconciler.preview` the one dry run**, and there is no scoped re-ingest below a vault (see the 2026-09-22 amendment). `POST /api/ingest/file` (single file) and `POST /api/ingest/bundle` (manifest-listed files) remain — neither is a directory ingest. <!-- historical -->": {
            "/api/ingest/vault": Allow(_adr070),
            "/api/ingest/domain": Allow(_adr070),
            "ingest_vault": Allow(_adr070),
            "dry_run=True": Allow(_adr070),
            "DryRunPreview": Allow(_adr070),
            "check_existing_entities": Allow(_adr070),
            "ingest_user_activities": Allow(_adr070),
            "/api/ingest/file": Allow(_adr070),
            "/api/ingest/bundle": Allow(_adr070),
        },
        "**Amendment (2026-09-22, Mike's ruling — one ingestion system).** The two doors the first amendment left standing are deleted, with everything only they reached. `POST /api/ingest/bundle` → `UnifiedIngestionService.ingest_bundle` → `batch.ingest_bundle` (`manifest.yaml` → `import_order` → `find_entity_file` → per-file `ingest_file`, reported as `BundleStats`): nothing ever posted to it, no `manifest.yaml` exists in either vault or the repo (the five SEL bundles left the tree with `yaml_templates/` in 2026-03), and its one capability — caller-ordered phases — is what the two-phase directory ingest makes unnecessary (every node lands before any edge; same-sync forward references resolve on one pass). `POST /api/ingest/file` and the dashboard's \"Ingest File\" card: the card had posted without the CSRF header since the door was CSRF-protected on 2026-04-19, so every click 403'd for five months and nobody noticed — and a one-file re-sync is what smart mode already is (an edited file is the only one the walk re-processes; `--force` re-processes the rest). With them go `_validate_ingestion_path` / `_resolve_allowed_ingestion_roots` / `_reject_symlink_file` and the `SKUEL_INGESTION_ALLOWED_PATHS` knob — a path allowlist for HTTP doors that no longer exist (the reconciler resolves roots from vault descriptors, never from a request body) — and `scripts/ingest_nous.py` + `scripts/generate_kus_from_moc.py` + `core/utils/hierarchy_parser.py`, an initial-commit pair that generated a `ku:`-spelled file per MOC heading (the colon spelling is retired; the input MOC and output folder no longer exist; `moc: true` frontmatter is the ORGANIZES authoring surface). `ingest_file` the *method* stays: it is the per-file pipeline the walk runs and the vault UserEntry door. **Ruling 2's entry points are the three doors as built** — the two sync buttons and the script; the reconciler has no single-path variant. **A changed file is re-ingested by the next sync, the whole vault by `--force`; there is no single-path variant and none is scheduled** (Mike, 2026-09-22 — a forced re-ingest of one *unchanged* file is not a want, and smart mode already re-processes every file whose content changed). `ingestion_api.py` keeps one route, the chunk-regeneration admin tool. <!-- historical -->": {
            "/api/ingest/bundle": Allow(_adr070),
            "/api/ingest/file": Allow(_adr070),
            "ingest_bundle": Allow(_adr070, hits=2),
            "BundleStats": Allow(_adr070),
            "find_entity_file": Allow(_adr070),
            "_validate_ingestion_path": Allow(_adr070),
            "_resolve_allowed_ingestion_roots": Allow(_adr070),
            "SKUEL_INGESTION_ALLOWED_PATHS": Allow(_adr070),
            "ingest_nous": Allow(_adr070),
            "generate_kus_from_moc": Allow(_adr070),
            "hierarchy_parser": Allow(_adr070),
        },
        "| 2026-09-21 | Mike + Claude Code | **Decision 9 AMENDED** — Ruling 1 made true in code: `POST /api/ingest/vault` and `POST /api/ingest/domain/{domain_name}` (raw `ingest_directory` over a caller-chosen sub-directory, no consumer) deleted with `ingest_vault`, the `dry_run` preview mode of `ingest_directory` and its two fragments; the reconciler is the one directory door, `VaultReconciler.preview` the one dry run. | 1.1 |": {
            "/api/ingest/vault": Allow(_adr070),
            "/api/ingest/domain": Allow(_adr070),
            "ingest_vault": Allow(_adr070),
        },
        "| 2026-09-22 | Mike + Claude Code | **Decision 9 AMENDED again — one ingestion system.** `POST /api/ingest/file` (+ the dashboard card that had 403'd since 2026-04-19) and `POST /api/ingest/bundle` (+ `ingest_bundle`, `BundleStats`, `find_entity_file`; no manifest ever existed) deleted with the HTTP path allowlist (`_validate_ingestion_path`, `SKUEL_INGESTION_ALLOWED_PATHS`) and the nous generator pair (`ingest_nous.py`, `generate_kus_from_moc.py`, `hierarchy_parser.py`). Ruling 2's entry points restated as the three doors built; Resolved Design Question 1 restated as built (one trigger). | 1.2 |": {
            "/api/ingest/file": Allow(_adr070),
            "/api/ingest/bundle": Allow(_adr070),
            "ingest_bundle": Allow(_adr070),
            "BundleStats": Allow(_adr070),
            "find_entity_file": Allow(_adr070),
            "_validate_ingestion_path": Allow(_adr070),
            "SKUEL_INGESTION_ALLOWED_PATHS": Allow(_adr070),
            "ingest_nous": Allow(_adr070),
            "generate_kus_from_moc": Allow(_adr070),
            "hierarchy_parser": Allow(_adr070),
        },
    },
    "docs/decisions/ADR-073-journals-zero-persistence-vault-memory.md": {
        "`Pipeline.JOURNAL` is deleted. It had been authored-never-assigned since #479 re-stamped the": {
            "Pipeline.JOURNAL": Allow(_adr073)
        },
    },
    "docs/intelligence/ASKESIS_INTELLIGENCE.md": {
        "The former `ActivityReviewService` was split into two focused services:": {
            "ActivityReviewService": Allow(_askesis_intel)
        },
    },
    "docs/intelligence/MOC_INTELLIGENCE.md": {
        "**There is no `MOCService`, `MocNavigationService`, or `KuOrganizationService`.** MOC is not a service layer — it is emergent identity: any `Entity` with outgoing `ORGANIZES` edges *is* a MOC. The MOC operations are distributed across the ORGANIZES edge and existing services:": {
            "KuOrganizationService": Allow(_moc_intel),
            "MOCService": Allow(_moc_intel),
            "MocNavigationService": Allow(_moc_intel),
        },
    },
    "docs/migrations/ACTIVITY_UI_CODE_QUALITY_IMPROVEMENTS_2026-01-24.md": {
        "Mock(status=KuStatus.COMPLETED),": {"KuStatus": Allow(_m_actui)},
        "Mock(status=KuStatus.ACTIVE),": {"KuStatus": Allow(_m_actui)},
        "assert filtered[0].status == KuStatus.ACTIVE": {"KuStatus": Allow(_m_actui)},
    },
    "docs/migrations/DOMAINCONFIG_MIGRATION_COMPLETE.md": {
        "_completed_statuses: ClassVar[list[str]] = [KuStatus.COMPLETED.value]": {
            "KuStatus": Allow(_m_domcfg)
        },
        "completed_statuses=(KuStatus.COMPLETED.value,),": {"KuStatus": Allow(_m_domcfg, hits=4)},
        "_completed_statuses = [KuStatus.COMPLETED.value]": {"KuStatus": Allow(_m_domcfg)},
        "if not self.supports_user_progress and self.mastery_threshold != 0.7:": {
            "supports_user_progress": Allow(_m_domcfg_progress)
        },
        "_supports_user_progress = True": {"supports_user_progress": Allow(_m_domcfg_progress)},
        "_dto_class = TaskDTO": {
            "TaskDTO": Allow(_dto_migration, hits=2),
            "dto_class": Allow(_dto_migration, hits=2),
        },
        "dto_class=TaskDTO,": {
            "TaskDTO": Allow(_dto_migration, hits=3),
            "dto_class": Allow(_dto_migration, hits=3),
        },
        "dto_class=LsDTO,": {"dto_class": Allow(_dto_migration)},
        "dto_class=GoalDTO,": {
            "GoalDTO": Allow(_dto_migration),
            "dto_class": Allow(_dto_migration),
        },
    },
    "docs/migrations/DOMAIN_BACKENDS_POSITION_2_COMPLETE_2026-03-01.md": {
        "- `submissions_sharing_service.py` — bypassed the backend entirely, wired to `QueryExecutor`": {
            "submissions_sharing_service": Allow(_m_backends)
        },
        "8 SHARES_WITH relationship methods moved from `submissions_sharing_service.py`.": {
            "submissions_sharing_service": Allow(_m_backends)
        },
        "| `check_access(entity_uid, user_uid)` | Owner OR shared access check |": {
            "check_access": Allow(_adr088_2b)
        },
        "| `verify_shareable(entity_uid)` | Must be COMPLETED to share |": {
            "verify_shareable": Allow(_m_backends)
        },
        "| `progress_feedback_generator.py` | Reads Tasks/Goals/Habits for cross-domain aggregation |": {
            "progress_feedback_generator": Allow(_m_backends)
        },
        "| `activity_review_service.py` | Cross-domain snapshot queries |": {
            "activity_review_service.py": Allow(_m_backends)
        },
        "| `core/services/submissions/submissions_sharing_service.py` | `executor: QueryExecutor` → `backend: SubmissionOperations` |": {
            "submissions_sharing_service": Allow(_m_backends)
        },
        "- `SharingBackend`, `HabitCompletion`, `Transcription`, `PrincipleReflection`, `UserProgress`, `Askesis`, `ActivityReport`, `ExpensePure`, `InvoicePure`": {
            "ExpensePure": Allow(_m_backends)
        },
    },
    "docs/migrations/DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md": {
        "- Uses `create_drawer_layout()` from `ui/patterns/drawer_layout.py`": {
            "create_drawer_layout": Allow(_m_routecfg, hits=2)
        },
        "return create_drawer_layout(": {"create_drawer_layout": Allow(_m_routecfg)},
        "3. Uses reusable `create_drawer_layout()` component": {
            "create_drawer_layout": Allow(_m_routecfg)
        },
    },
    "docs/migrations/LATERAL_RELATIONSHIPS_COMPLETE_2026-01-31.md": {
        "blocking = await services.tasks_lateral.get_blocking_tasks(": {
            "get_blocking_tasks": Allow(_m_lateral)
        },
        "async def get_blocking_tasks(task_uid, user_uid):": {
            "get_blocking_tasks": Allow(_m_lateral)
        },
        "return await services.tasks_lateral.get_blocking_tasks(": {
            "get_blocking_tasks": Allow(_m_lateral)
        },
    },
    "docs/migrations/LIFEPATH_DOCUMENTATION_UPDATES_2026-02-03.md": {
        "- `sel_routes.py` - Social-emotional learning (drawer layout, 562 lines)": {
            "sel_routes": Allow(_m_lifepath, hits=2)
        },
    },
    "docs/migrations/PROFILE_HUB_MODERNIZATION_2026-02-01.md": {
        'Migrated Profile Hub from legacy `ProfileLayout` class to modern `BasePage` architecture with a custom `/nous`-style sidebar. Implemented SKUEL\'s "One Path Forward" philosophy by completely removing legacy code with zero deprecation period.': {
            "ProfileLayout": Allow(_m_profile)
        },
        "ProfileLayout (Div only)": {"ProfileLayout": Allow(_m_profile)},
        "layout = ProfileLayout(title, domains, ...)": {"ProfileLayout": Allow(_m_profile)},
    },
    "docs/migrations/SEL_ROUTES_MIGRATION_2026-02-03.md": {
        "sel_routes.py (730 lines)": {"sel_routes": Allow(_m_selroutes)},
        "sel_routes.py (35 lines)": {"sel_routes": Allow(_m_selroutes)},
        "**File:** `/adapters/inbound/sel_routes.py`": {"sel_routes": Allow(_m_selroutes)},
        "def create_sel_routes(app, rt, services, _sync_service=None):": {
            "sel_routes": Allow(_m_selroutes)
        },
        '__all__ = ["create_sel_routes"]': {"sel_routes": Allow(_m_selroutes)},
        "return create_drawer_layout(": {"create_drawer_layout": Allow(_m_selroutes)},
        "3. `/adapters/inbound/sel_routes.py` (730 → 35 lines, -95.2%)": {
            "sel_routes": Allow(_m_selroutes)
        },
        "4. `/adapters/inbound/sel_routes.py.backup` (730 lines, preserved original)": {
            "sel_routes": Allow(_m_selroutes)
        },
        "git checkout HEAD -- adapters/inbound/sel_routes.py": {"sel_routes": Allow(_m_selroutes)},
        "cp adapters/inbound/sel_routes.py.backup adapters/inbound/sel_routes.py": {
            "sel_routes": Allow(_m_selroutes, hits=2)
        },
    },
    "docs/migrations/SEL_UX_MODERNIZATION_2026-02-03.md": {
        "- `adapters/inbound/sel_routes.py` (~150 lines refactored)": {
            "sel_routes": Allow(_m_selux)
        },
        "- `adapters/inbound/sel_routes.py` (+80 lines for API endpoints)": {
            "sel_routes": Allow(_m_selux)
        },
        "$ uv run python -c \"from adapters.inbound.sel_routes import create_sel_routes; print('✓')\"": {
            "sel_routes": Allow(_m_selux, hits=2)
        },
        "| `adapters/inbound/sel_routes.py` | ~350 | Refactor + Features | BasePage + HTMX + tracking |": {
            "sel_routes": Allow(_m_selux)
        },
    },
    "docs/migrations/UID_STANDARDIZATION_MIGRATION_2026-01-30.md": {
        "| KU | `ku.domain.topic` | `generate_knowledge_uid()` | ✅ Dot (hierarchical) |": {
            "generate_knowledge_uid": Allow(_m_kuuid)
        },
        'DEFAULT_DEV_USER = os.getenv("SKUEL_DEFAULT_DEV_USER", "user.mike")': {
            "DEFAULT_DEV_USER": Allow(_m_devuser, hits=2)
        },
        'DEFAULT_DEV_USER = os.getenv("SKUEL_DEFAULT_DEV_USER", "user_mike")': {
            "DEFAULT_DEV_USER": Allow(_m_devuser, hits=2)
        },
        '# If SKUEL_DEFAULT_DEV_USER is not set, defaults to "user.mike" for backwards compatibility': {
            "DEFAULT_DEV_USER": Allow(_m_devuser)
        },
        '# If SKUEL_DEFAULT_DEV_USER is not set, defaults to "user_mike" (underscore convention)': {
            "DEFAULT_DEV_USER": Allow(_m_devuser)
        },
        "TaskUID = str  # Format: task_{random8}": {"TaskUID": Allow(_m_uid_alias)},
        "specialized generators (generate_knowledge_uid, etc.)": {
            "generate_knowledge_uid": Allow(_m_kuuid)
        },
        "def test_generate_knowledge_uid_uses_dot():": {"generate_knowledge_uid": Allow(_m_kuuid)},
        'uid = UIDGenerator.generate_knowledge_uid("meditation", domain_uid="dom.yoga")': {
            "generate_knowledge_uid": Allow(_m_kuuid)
        },
    },
    "docs/migrations/UNIVERSAL_HIERARCHICAL_PATTERN_FINAL_2026-01-30.md": {
        "- Flattened `generate_knowledge_uid()`": {"generate_knowledge_uid": Allow(_m_kuuid)},
    },
    "docs/migrations/USER_UID_CANONICALIZATION_2026-05.md": {
        "- `TypeConverter.normalize_user_uid()` — one-time normalizer used by the migration only.": {
            "normalize_user_uid": Allow(_m_normuser)
        },
        "Rewrites every `:Entity.user_uid` not starting `user_` to canonical form": {
            "Entity.user_uid": Allow(_m_useruid)
        },
    },
    "docs/migrations/assignments-refactoring-2026-01-25.md": {
        '"ProcessorType",': {"ProcessorType": Allow(_m_assign)},
    },
    "docs/migrations/health-score-enum-improvement-2026-01-25.md": {
        "- `KuStatus` (activity domains)": {"KuStatus": Allow(_m_health)},
        "| `KuStatus` | `is_terminal()`, `is_active()`, `get_color()` |": {
            "KuStatus": Allow(_m_health)
        },
    },
    "docs/patterns/MODEL_TO_ADAPTER_DYNAMIC_ARCHITECTURE.md": {
        "| `SubmissionsBackend` | `submissions_sharing_service.py` — 8 SHARES_WITH methods |": {
            "submissions_sharing_service": Allow(_m2a)
        },
    },
    # The arc's record, granted in bulk because naming the retired identifier IS the
    # finding.
    "docs/roadmap/done/submission-sharing-arc.md": {
        'stay as they are: the membership gates" above named `verify_teacher_has_group_access`, which': {
            "verify_teacher_has_group_access": Allow(_review_gate_name)
        },
        "- `UpdateRequestBase` / `ResponseBase` / `ListResponseBase` stay: the deleted entity-wide": {
            "ResponseBase": Allow(_sharing_arc_bases),
            "ListResponseBase": Allow(_sharing_arc_bases),
        },
        "classes were not their only inheritors (`TaskUpdateRequest`, `TaskResponse`, the template": {
            "TaskResponse": Allow(_sharing_arc_bases)
        },
        "`shared`/`team` (`dto_helpers.py:110-129`), and until the restart the post-2b code still writes": {
            "dto_helpers": Allow(_dto_done_record)
        },
        "- PR 2a: the new code raises on `shared` (`dto_helpers.py:110-129`), and the post-2b writers still": {
            "dto_helpers": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/task-update-future-completion-date.md": {
        "3. **`TaskStatusUpdateRequest` has zero callers** — a dead model carrying its own": {
            "TaskStatusUpdateRequest": Allow(_future_completion)
        },
    },
    "docs/roadmap/done/update-intents.md": {
        "delete `BaseUpdatePayload` only if unused after.": {
            "BaseUpdatePayload": Allow(_update_intents)
        },
        "using the existing principle as the base) and `decision_criteria` (absent from `Principle`/`PrincipleDTO`).": {
            "PrincipleDTO": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/entity-base-groundwork.md": {
        "renames `NonKuDomain` in 46 doc places, and the stale-names allowlist is anchored by line number": {
            "NonKuDomain": Allow(
                "the groundwork arc's closed ledger (done/) names the enum as it was called when it planned the rename"
            )
        },
    },
    "docs/roadmap/done/docs-defiction-pass.md": {
        '| `SEL_ADAPTIVE_CURRICULUM.md` (`status: production`, stamped 2026-09-17) names `/sel/{category}`, `create_sel_sidebar_layout`, `adaptive_sel` | **Still there.** Routes `/sel`, `/sel/{category}` were deleted in `27f6ef2a8` (2026-02-08, "SEL is a navigation lens, not a domain" — `sel_routes.py` + `sel_ui.py` deleted). `adaptive_sel` was absorbed into `PsService.adaptive` (`PsAdaptiveService`, 3 public methods; `track_page_view` is gone). The API survives renamed under `/api/path-steps/{journey,curriculum/{category},journey-html,curriculum-html/{category}}`; the two `-html` fragments have **no UI consumer**. Someone already half-retensed it: parentheticals like "(absorbed into … February 2026)" sit beside the intact fictional UI section and the `production` status | wired-then-removed (UI) + renamed (service, API) — **D3 test case** |': {
            "sel_routes": Allow(_defiction)
        },
        "- `UnifiedUserContext.build()` is cited in 6 live docs/skills (9 sites); the class is": {
            "UnifiedUserContext": Allow(_defiction)
        },
        "`Expense` (as a class), `_get_learning_context()`, `Entity.user_uid` (the field lives on": {
            "Entity.user_uid": Allow(_defiction),
            "_get_learning_context": Allow(_defiction),
        },
        "`histogram_quantile()`), **~6 real** (`UnifiedUserContext`, `HabitConsistencySignal`, `Expense`,": {
            "UnifiedUserContext": Allow(_defiction)
        },
        "`Entity.user_uid`, `_get_learning_context()`, `DomainConfig.cross_domain_relationship_types` is on": {
            "DomainConfig.cross_domain_relationship_types": Allow(_defiction),
            "Entity.user_uid": Allow(_defiction),
            "_get_learning_context": Allow(_defiction),
        },
        '| **3 — OWNERSHIP_VERIFICATION.md — #1382** | delete the 47-route changelog section; retense its 14 history lines; the doc keeps its rule (`verify_entity_ownership`, `require_owned_entity`, the 404 contract) | **S** | re-measure precision #1 | the biggest cluster is one section. **Measured on the merge commit `477aa039b` (2026-09-20):** file 63 claims → 2, fiction 62 → 0 (the changelog section AND its "Status: Complete" table — the same changelog twice); corpus 1605 → 1544 claims, **189 → 127 fiction in 46 files** (44 in `decisions/`), history 16 · family-prefix 36 · relative-suffix 49 · negated 16 · 2+1 marker-skipped; line-blind site-set diff = 0 new; false positives 0 of 62 touched. `--docs` on the file 5 → 0 (the brief\'s "14 history lines" was the prototype\'s count; the shipped class reads 5). **Precision draw 1: 15/30 = 50%** (seed `"docs-defiction-pr3"`, population 127; FP classes: history-vocabulary miss 9, negation-grammar miss 2, dead directory citation 2, planned-without-marker 1, segment-vocabulary 1; 12 of 30 drawn were ADR sites, 7 of those not a claim). Ride-along: `with_ownership` (never a consumer) + `require_ownership_query` (consumers shelved `67ec268e8`) deleted, → `stale_names.DELETED`. Codex 3 rounds / 3 findings, all real, two on the same point: the doc\'s UI example must return the helper\'s 404, and a fragment\'s 200 banner is a defect against the invariant, not an exception. Rulings handed to Mike: `OwnershipRouteFactory` has ZERO registrations since `67ec268e8` (re-adopt vs delete); the fragment-404 convention (`htmx:beforeSwap` opt-in); 30 inline owner compares (ADR-085 §4). The PR body carries the draw-1 table and the three rulings handed to Mike |': {
            "OwnershipRouteFactory": Allow(_defiction),
            "require_ownership_query": Allow(_defiction),
            "with_ownership": Allow(_defiction),
        },
        '| **4 — domains + skills — #1385** | `domains/{moc,ku,user_entry,finance}.md`, `learning-loop/reference.md` (9), `curriculum-domains/{SKILL,QUICK_REFERENCE}.md`, `domain-route-config/PATTERNS.md`, `fasthtml/{routing-patterns,QUICK_REFERENCE}.md` (rewrite to SKUEL routes — ruled, no carve-out) | **M** | re-measure precision #2 | renamed → repoint. **Measured on the PR head `9efd70b13` (2026-09-20; merge `70f0a74b4` reads 1620 claims / 1421 matched — 17 Codex rounds added matched examples, the 92-site fiction set never moved):** corpus 1552 → 1598 claims, **127 → 92 fiction in 34 files** (44 in `decisions/`), history 16 · family-prefix 26 · relative-suffix 41 · negated 20 · 2 + 2 marker-skipped; the ten files 32 → 0 fiction, fences 12 → 0 (`routing-patterns.md`), `--docs` 22 → 6; site-set diff 0 new; false positives 5 of 35 touched (2 dead-directory citations, 1 planned, finance.md\'s history + plan pair). **Precision draw 2: 17/30 = 56.7%** (seed `"docs-defiction-pr4"`, population 92; FP classes: history-vocabulary miss 5, negation-grammar miss 2, dead directory/file citation 3, segment-vocabulary table 2, two-segment relative citation 1; 14 of 30 drawn were ADR sites, 7 of those not a claim) — **criterion (4)\'s advisory branch is live**. Two brief premises measured false: "every SKUEL path param is a `str` uid" (calendar/journal period routes annotate `int`; the true sentence is *no converter is registered*) and "query params for all API routes" (186 of 598 API paths take a path uid). The KU CRUD API\'s `git log -S` "successor" is the PathStep API — a successor can serve a different entity. Ride-alongs: `KuOrganizationService` rename chain (→ `stale_names.RENAMED`, 5 sites), `CURRICULUM_GROUPING_PATTERNS.md`\'s inverted service-size section, the queued `<!-- planned -->`. **Codex 17 rounds / 28 findings, ALL in sentences written while fixing fiction** — the recurring one: the facade is not the mixin (`organize`/`get_organization_view`/`get_navigation` gate on `ps_core.get()` = `:PathStep`; only four edge-level reads are entity-generic). **Handed to Mike (P1):** the ORGANIZES read routes are unauthenticated over `:Entity` — a personal `moc: true` UserEntry map is readable by anyone; fix priced in the PR body. The PR body carries the draw-2 table and the P1 pricing |': {
            "KuOrganizationService": Allow(_defiction)
        },
        '| **5 — architecture/patterns tail + code docstrings — #1388** | `REPORT_ARCHITECTURE`, `ADMIN_DASHBOARD_ARCHITECTURE`, `SHARING_PATTERNS`, `AUTH_PATTERNS`, `ROUTE_AUTH_REQUIREMENTS`, `ROUTE_FACTORIES`, `INTELLIGENCE_*`, `PATHSTEP_CONTENT_ARCHITECTURE`, `SHELL_FIRST_PAGE_PATTERN:205`, `UI_COMPONENT_PATTERNS.md:101` (emoji icons), the `adapters/inbound/` docstrings; the §2 (b) symbols → `stale_names` | **M** | — | the tail is flat (≤4/file). **Measured on the merge commit `079ce77ba` (2026-09-21):** corpus 1631 → 1637 claims, **92 → 44 fiction in 14 files — every one in `decisions/`** (the 48 non-ADR sites in 23 files → 0), history 15 · family-prefix 23 · relative-suffix 39 · negated 33 · 2 + 3 marker-skipped; site-set diff 0 new; false positives 3 of 48 touched (history-vocabulary: "The retired `/x`" ×1, a findings record\'s "was removed" on the previous line ×2 — negated in place, vocabulary not widened). `INTELLIGENCE_ROUTE_FACTORY_USAGE.md` deleted (a five-route API in no `.py` at any commit) and `FINANCE_CATEGORIES_GUIDE.md` deleted (578 lines "kept for archaeology" past its own deletion condition). (b): 3 RENAMED (`UnifiedUserContext`, `Entity.user_uid`, `DomainConfig.cross_domain_relationship_types` — a fictional namespace on a real `DomainRelationshipConfig` member), 6 DELETED (`MOCService`, `MocNavigationService`, `_get_learning_context`, `ExpensePure`/`ExpenseDTO`/`ExpenseCreateRequest`), `HabitConsistencySignal` **declined** (a proposal that says so on every mention); 63 doc hits → 0. Inbound docstrings: 30 dead route claims (not the brief\'s 9 — a docstring+comment scan, not a grep). `/toggle` + `/decide` deleted from `skuel.js`\'s announce taxonomy (no registered route ever contained them since `67ec268e8`). **Three live defects found through docstring claims:** the admin role form and the exercise editor both post to unregistered paths (handed to Mike, priced); the intelligence context route leaked its tuple `Result` under `Result[Any]` (fixed — Codex round 4). Codex 4 rounds / 5 findings, all real, all in sentences written while fixing. The PR body carries the 30 docstring routes and the nine (b) verdicts |': {
            "DomainConfig.cross_domain_relationship_types": Allow(_defiction),
            "Entity.user_uid": Allow(_defiction),
            "ExpenseCreateRequest": Allow(_defiction),
            "ExpenseDTO": Allow(_defiction),
            "ExpensePure": Allow(_defiction),
            "MOCService": Allow(_defiction),
            "MocNavigationService": Allow(_defiction),
            "UnifiedUserContext": Allow(_defiction),
            "_get_learning_context": Allow(_defiction),
        },
        "| **6 — `decisions/` — #1390** | 44 route claims in 14 ADRs + the 12 `[line]` rows (the brief's \"32 + 8 in 12\" was the prototype's count): standing vs narrative per B4's worksheet method (reproduce the successor first — 4 of B4's worksheet verdicts were wrong) | **S** | — | red in the authority tier means rot. **Measured on the merge commit `6193a1bb1` (2026-09-21):** corpus 1637 → 1648 claims, **44 → 0 fiction**, history 19 · family-prefix 22 · relative-suffix 41 · negated 42 · 28 + 3 marker-skipped, 0 stale markers; `[line]` 12 → 0; site-set diff 0 new; **false positives 21 of 44 touched** (history-vocabulary 9, negation-grammar 8 — ADR-038's six-route list under a previous-sentence negation is most of it — dead directory 3, shape 1; the FP-heavy tier both draws predicted). `./dev health` GREEN — and it was red on Mike's machine for a second reason hidden behind the 12 rows: `dead_modules.py` walked the gitignored `plans/` prototypes (fixed — `plans` never scanned, the clone-independent rule `dead_doc_links` already states). Verdicts from the tree: ADR-018/019's `{uid}` path spellings never matched a decorator (the initial commit already registered `?uid=`); `/webhooks/stripe` + `/webhooks/chargekeep` in no `.py` at any commit; `/admin/component-gallery` never existed; `/home` gone in two hops (`1cb65580d`, #1377). Standing sections read through the doorway: ADR-002's \"mastery threshold 0.7\" was never built, ADR-004's output shape is `ReadyToLearnResult`, ADR-058's endpoint list was 8 → 5 with the habits fragment unlisted. **Codex: 1 round, 0 findings** (the first clean first round of the arc). Handed to Mike: `POST /api/ingest/domain/{domain_name}` is a second live directory-ingest door with no consumer (contradicts ADR-070 Decision 9). The PR body carries the standing-vs-narrative worksheet |": {
            "/api/ingest/domain": Allow(_defiction)
        },
        "section first predicted for `DELETED`: `UnifiedUserContext`, `Entity.user_uid` and": {
            "Entity.user_uid": Allow(_defiction),
            "UnifiedUserContext": Allow(_defiction),
        },
        "`DomainConfig.cross_domain_relationship_types` are RENAMED (each is a real member under a": {
            "DomainConfig.cross_domain_relationship_types": Allow(_defiction)
        },
        "namespace that never existed, so there is something to point at); `_get_learning_context`,": {
            "_get_learning_context": Allow(_defiction)
        },
        "`MOCService`, `MocNavigationService`, `ExpensePure`, `ExpenseDTO` and `ExpenseCreateRequest`": {
            "ExpenseCreateRequest": Allow(_defiction),
            "ExpenseDTO": Allow(_defiction),
            "ExpensePure": Allow(_defiction),
            "MOCService": Allow(_defiction),
            "MocNavigationService": Allow(_defiction),
        },
    },
    "docs/roadmap/symbol-claims-in-docs.md": {
        "| fictional namespace, real members | the members shipped; the class around them never did (`UnifiedUserContext` is the module's name, not a class; `DomainConfig.cross_domain_relationship_types` is a real member of `DomainRelationshipConfig`) | repoint to the real namespace — spot-checking the member finds it and concludes the doc is right |": {
            "DomainConfig.cross_domain_relationship_types": Allow(_symbol_queue),
            "UnifiedUserContext": Allow(_symbol_queue),
        },
    },
    "docs/roadmap/done/feedback-loop-ux-arc2.md": {
        "the single rule; `NEEDS_REVIEW_STATUSES` stays action-form-availability only).": {
            "NEEDS_REVIEW_STATUSES": Allow(_ux_arc2)
        },
    },
    "docs/roadmap/done/dead-doc-links-sweep-queue.md": {
        "`Pipeline.JOURNAL` is **authored, never assigned** — no service sets it, but the": {
            "Pipeline.JOURNAL": Allow(_sweep_q)
        },
    },
    # The Activity Links arc's records of the principle ↔ goal, principle ↔ choice,
    # task ↔ goal and event ↔ principle collapses.
    "docs/INDEX.md": {
        "| **[ADR-090: One Link per Fact, a View per Domain](decisions/ADR-090-one-link-per-fact-a-view-per-domain.md)** | **Implemented 2026-10-08 (Activity Links arc, ruled 2026-10-04, PRs #1498–#1508; the arc's PR ledger in `done/` is the record): a link between two Activities is one stored edge, shown on both pages and named by each domain from its own perspective (no provenance property); two links between a pair only where the two directions say different things (inspires/embodies, inspired-by/affects, informs/impacts); the same verb across domains (habits and principles support goals and inform choices; tasks and events contribute to goals, and both count toward progress; a cancelled contribution is left out). Each page shows its links from the registry, in its own words. Six edge types leave the links between Activities: `GUIDES_GOAL`, `GUIDED_BY_PRINCIPLE`, `GUIDES_CHOICE`, `INFORMED_BY_PRINCIPLE`, `FULFILLS_GOAL`, `PRACTICED_AT_EVENT` (`GUIDED_BY_PRINCIPLE` survives for the PathStep's use while O2 is deferred — its own case file). Scope: storage and visibility — link controls are the next arc (the follow-ons case file)** |": {
            "FULFILLS_GOAL": Allow(_links_arc),
            "GUIDES_CHOICE": Allow(_links_arc),
            "GUIDES_GOAL": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
            "PRACTICED_AT_EVENT": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates, hits=2),
        },
        "| [The PathStep's `GUIDED_BY_PRINCIPLE` (O2)](roadmap/done/pathstep-guided-by-principle.md) | Closed 2026-11-24: retired with the PathStep's six instance channels — a step names Activities at the template grain only (ADR-091 § S2) |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
    },
    "docs/decisions/ADR-015-mega-query-rich-queries-completion.md": {
        "> The Principles rich query no longer traverses `GUIDES_GOAL` and projects no `guided_goals`: the type is": {
            "GUIDES_GOAL": Allow(_links_arc)
        },
        "- `GUIDES_GOAL` → Goal (LIMIT 10)": {"GUIDES_GOAL": Allow(_links_arc)},
        "- `GUIDES_CHOICE` → Choice (LIMIT 10)": {"GUIDES_CHOICE": Allow(_links_arc)},
        "- `INFORMED_BY_PRINCIPLE` → Principle (LIMIT 10)": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "- `PRACTICED_AT_EVENT` (incoming) → Habit (LIMIT 10)": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "> The Events rich query no longer traverses `PRACTICED_AT_EVENT` and projects no `practiced_habits`: the type is": {
            "PRACTICED_AT_EVENT": Allow(_links_arc),
            "practiced_habits": Allow(_links_arc),
        },
    },
    "docs/decisions/ADR-026-unified-relationship-registry.md": {
        "- Choice ingestion created `ALIGNED_WITH_PRINCIPLE` edges while services queried `INFORMED_BY_PRINCIPLE` — undiscovered bug": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "4. `ALIGNED_WITH_PRINCIPLE` → `INFORMED_BY_PRINCIPLE` (Choice→Principle only)": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        'BUILDS_HABIT = "BUILDS_HABIT"              # (lesson)-[:BUILDS_HABIT]->(habit)  [moved from PS to Lesson, March 2026]': {
            "BUILDS_HABIT": Allow(_step_templates, hits=3)
        },
        'ASSIGNS_TASK = "ASSIGNS_TASK"              # (lesson)-[:ASSIGNS_TASK]->(task)  [moved from PS to Lesson, March 2026]': {
            "ASSIGNS_TASK": Allow(_step_templates, hits=3)
        },
        "dto_class: type": {"dto_class": Allow(_dto_adr_record)},
    },
    "docs/decisions/ADR-057-activity-domain-sibling-signals.md": {
        "Today, the **grammar of mutual influence is largely wired in the graph** — roughly 18 cross-domain relationships connect the 6 Activity Domains (`SUPPORTS_GOAL`, `EMBODIES_PRINCIPLE`, `GUIDED_BY_PRINCIPLE`, `IMPACTS_HABIT`, `DEMONSTRATES_PRINCIPLE`, `TRIGGERS_CHOICE`, `CONTRIBUTES_TO_GOAL`, `INFORMED_BY_PRINCIPLE`, …).": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| Values anchor direction | Principles | Goals | `GUIDED_BY_PRINCIPLE` |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "> link is one edge, and no goal writes or reads `GUIDED_BY_PRINCIPLE` (retired whole 2026-11-24 with the": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
    },
    "docs/decisions/ADR-090-one-link-per-fact-a-view-per-domain.md": {
        "`GUIDES_GOAL` when written at the principle and `GUIDED_BY_PRINCIPLE` when written at the goal.": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "Principle and choice repeat the shape with `GUIDES_CHOICE` / `INFORMED_BY_PRINCIPLE`. No principle": {
            "GUIDES_CHOICE": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
        },
        "`FULFILLS_GOAL` only. An event's `CONTRIBUTES_TO_GOAL` and `CELEBRATES_GOAL`, and a choice's": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "`PRACTICED_AT_EVENT` fits none of the four: both ends read it, with two meanings. The principle": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "`practiced_habits`, and the user-context statement matches it as habit → event.": {
            "practiced_habits": Allow(_links_arc)
        },
        "live edges: a principle ↔ goal link made at either end (`GUIDES_GOAL`, `GUIDED_BY_PRINCIPLE`), a": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "principle → choice or principle → habit link made at the principle (`GUIDES_CHOICE`,": {
            "GUIDES_CHOICE": Allow(_links_arc)
        },
        "`PRACTICED_AT_EVENT`, `EXECUTES_TASK`, `IMPLEMENTS_CHOICE`, and the event ↔ choice pair": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "(`TRIGGERS_CHOICE`, `SCHEDULES_EVENT`). Only `FULFILLS_GOAL` and `DEMONSTRATES_PRINCIPLE` are shown": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "Six edge types leave the links between Activities: `GUIDES_GOAL`, `GUIDED_BY_PRINCIPLE`,": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "`GUIDES_CHOICE`, `INFORMED_BY_PRINCIPLE`, `FULFILLS_GOAL` and `PRACTICED_AT_EVENT`. With them go the": {
            "FULFILLS_GOAL": Allow(_links_arc),
            "GUIDES_CHOICE": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
            "PRACTICED_AT_EVENT": Allow(_links_arc),
        },
        "for the PR that retires `FULFILLS_GOAL`), and the event's `practiced_habits` view (its registry": {
            "FULFILLS_GOAL": Allow(_links_arc),
            "practiced_habits": Allow(_links_arc),
        },
        "task → habit, event → task and task → choice pairs (§6). `GUIDES_CHOICE`, `INFORMED_BY_PRINCIPLE`": {
            "GUIDES_CHOICE": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
        },
        "and `PRACTICED_AT_EVENT` hold no stored edges today, so retiring them moves nothing.": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "(PR 2); its Context paragraph lists `GUIDED_BY_PRINCIPLE` and `INFORMED_BY_PRINCIPLE` among the": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "include `GUIDES_GOAL` (`guided_goals`, PR 2), `GUIDES_CHOICE` (`guided_choices`) and": {
            "GUIDES_CHOICE": Allow(_links_arc),
            "GUIDES_GOAL": Allow(_links_arc),
        },
        "`INFORMED_BY_PRINCIPLE` (`guiding_principles`, PR 3), and `PRACTICED_AT_EVENT` (the event's": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
            "PRACTICED_AT_EVENT": Allow(_links_arc),
        },
        "`practiced_habits`, PR 5).": {"practiced_habits": Allow(_links_arc)},
        "the type name their kind. §7 as built: `GUIDES_GOAL` is retired whole and no goal writes or reads": {
            "GUIDES_GOAL": Allow(_links_arc)
        },
        "name their kind (`informing_principles`, `informing_habits`). §7 as built: `GUIDES_CHOICE` and": {
            "GUIDES_CHOICE": Allow(_links_arc)
        },
        "`INFORMED_BY_PRINCIPLE` are retired whole, while the doors that made the link (the principle's": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "§5); event ↔ principle is one `DEMONSTRATES_PRINCIPLE` edge, and `PRACTICED_AT_EVENT` is retired": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "ruling: the PathStep's `GUIDED_BY_PRINCIPLE` (§7, O2).": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "Five of the six retire outright. `GUIDED_BY_PRINCIPLE` also has a source outside the Activities: a": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "now its own case file, [The PathStep's `GUIDED_BY_PRINCIPLE` (O2)](../roadmap/done/pathstep-guided-by-principle.md).": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "Until it is settled, `GUIDED_BY_PRINCIPLE` stays in the enum with that one source and the goal's": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "> `principle_uids` retired with its five sibling instance channels and `GUIDED_BY_PRINCIPLE` left": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`GUIDED_BY_PRINCIPLE` for a PathStep's guiding principles), and a property of the registry that can": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "patterns that named edges nothing carries — a task's `GUIDED_BY_PRINCIPLE`, `ADVANCES_GOAL`,": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        'direction" row (Principles → Goals) names `GUIDED_BY_PRINCIPLE`, which becomes `SUPPORTS_GOAL`': {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`GUIDED_BY_PRINCIPLE` ([O2](../roadmap/done/pathstep-guided-by-principle.md)), the work R8 put after the": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "out of the count (R11, §5); the PathStep's `GUIDED_BY_PRINCIPLE` (O2) is deferred (§7).": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`GUIDED_BY_PRINCIPLE`, while the doors that made the link (the principle's link door, the goal's": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "- 2026-11-24 — O2 settled: `GUIDED_BY_PRINCIPLE` retired with the PathStep's instance channels": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
    },
    "docs/decisions/ADR-001-unified-user-context-single-query.md": {
        "OPTIONAL MATCH (task)-[:FULFILLS_GOAL]->(goal:Goal)": {
            "FULFILLS_GOAL": Allow(_links_arc, hits=2)
        },
    },
    "docs/patterns/CYPHER_VOCABULARY_FINDINGS.md": {
        "canonical `FULFILLS_GOAL|SUPPORTS_GOAL|CONTRIBUTES_TO_GOAL` alternation in": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "(`BUILDS_HABIT`, `ASSIGNS_TASK`, `SCHEDULES_EVENT`, `SUPPORTS_GOAL`,": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
        },
        "`GUIDED_BY_PRINCIPLE`, `INFORMS_CHOICE`) present, counted once in": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`_TraversalMixin.get_batch_cross_domain_context`, and the `habits` result key": {
            "get_batch_cross_domain_context": Allow(_dto_vocab_findings)
        },
        "- **`_TraversalMixin.get_batch_cross_domain_context` had no production caller.**": {
            "get_batch_cross_domain_context": Allow(_dto_vocab_findings)
        },
    },
    "docs/roadmap/done/activity-links-arc.md": {
        "the goal or the choice; the principle's page showed the choice-side link (`INFORMED_BY_PRINCIPLE`)": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        '| R5 | **Task → goal is "contributes"** (`CONTRIBUTES_TO_GOAL`, shared with events); `FULFILLS_GOAL` retires. A task may serve SEVERAL goals and counts toward each goal\'s progress. |': {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        '| R7 | **"Practiced at an event" is the event\'s link, read from the other side.** An event demonstrating a principle and the principle being practiced at the event are one fact ("the same, yet different perspectives"). So are an event reinforcing a habit and the habit being practiced at the event. `PRACTICED_AT_EVENT` retires. |': {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "| Principle → Goal | `GUIDES_GOAL` (written at the principle) and `GUIDED_BY_PRINCIPLE` (written at the goal) | ONE edge `SUPPORTS_GOAL`, with the importance level habits carry; both old types retire | R1, R2, R4 |": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| Principle → Choice | `GUIDES_CHOICE` (at the principle) and `INFORMED_BY_PRINCIPLE` (at the choice) | ONE edge `INFORMS_CHOICE`; both old types retire | R1, R2, R4 |": {
            "GUIDES_CHOICE": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
        },
        '| Task → Goal | `FULFILLS_GOAL` (one goal per task at the app doors and in `fulfills_goal_uid`, but the vault door writes one edge per `connections.fulfills_goal` target, O3; each edge counted toward its goal\'s progress) and `CONTRIBUTES_TO_GOAL` (the task "link goal" door; never counted) | ONE edge `CONTRIBUTES_TO_GOAL`; a task may serve several goals and counts toward each; `FULFILLS_GOAL` retires | R5 |': {
            "FULFILLS_GOAL": Allow(_links_arc, hits=2)
        },
        '| Event ↔ Principle | `DEMONSTRATES_PRINCIPLE` and `PRACTICED_AT_EVENT` (declared principle → event; the event reads it as `practiced_habits`) | ONE edge `DEMONSTRATES_PRINCIPLE`: the event says "principles this event demonstrates", the principle "events where this principle is practiced"; `PRACTICED_AT_EVENT` retires | R7 |': {
            "PRACTICED_AT_EVENT": Allow(_links_arc, hits=2),
            "practiced_habits": Allow(_links_arc),
        },
        '| Event → Habit | `REINFORCES_HABIT` | ONE fact; the habit page names it "events where this habit is practiced"; the event\'s `practiced_habits` retires with `PRACTICED_AT_EVENT` | R7 |': {
            "PRACTICED_AT_EVENT": Allow(_links_arc),
            "practiced_habits": Allow(_links_arc),
        },
        "with the edge, but the two have already diverged. A vault task writes one `FULFILLS_GOAL` edge per": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "event ↔ principle link is one `DEMONSTRATES_PRINCIPLE` edge (`PRACTICED_AT_EVENT` retired), every": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "| `SUPPORTS_GOAL` (Principle → Goal; from PR 2) | ✓ / ✓ | ✓ / ✓ | `POST /api/principles/link` (`link_type=goal`), `POST /api/goals/link-principle` and goal create (`supporting_principle_uids`), each `weight: 1.0`, `essentiality: \"supporting\"`; the DSL's `@context(goal) @link(principle:…)` (through goal create); principle `connections.supports_goal` and goal `connections.supporting_principles` frontmatter (no properties). On 2026-10-04 the link was two edges: `GUIDES_GOAL` from the principle's door and `connections.guides_goal`, read at both ends by the registry and by neither page; `GUIDED_BY_PRINCIPLE` from the goal's doors and `connections.aligned_with_principle`, read at the goal only |": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| `INFORMS_CHOICE` (Principle → Choice; from PR 3) | ✓ / ✓ | ✓ / ✓ | `POST /api/principles/link` (`link_type=choice`) and `POST /api/choices/link-principle`, no properties; principle `connections.informs_choice` and choice `connections.informing_principles` frontmatter. On 2026-10-04 the link was two edges: `GUIDES_CHOICE` from the principle's door (no frontmatter field), read at both ends by the registry and by neither page; `INFORMED_BY_PRINCIPLE` from the choice's door (with `alignment_score`) and `connections.guided_by_principle`, read by the registry at the choice only |": {
            "GUIDES_CHOICE": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
        },
        "| `CONTRIBUTES_TO_GOAL` (Task → Goal; from PR 4) | ✓ / ✓ | ✓ / ✓ | task create (`contributes_to_goal_uids`; the create form's goal picker), the task update's `contributes_to_goal_uids` (a full replace), `POST /api/tasks/link-goal`, task frontmatter `connections.contributes_to_goal`, the DSL's `@context(task) @link(goal:…)` (every goal the line names), the goal task generator, the PathStep engagement spawn (`contributes_to_goal_template_uid`); no properties. On 2026-10-04 the link was two edges: `FULFILLS_GOAL` from create and update (`fulfills_goal_uid`), the vault (`connections.fulfills_goal`), the DSL and the generator, read at both ends and counted; and `CONTRIBUTES_TO_GOAL` from the link door alone, read at the task only and never counted |": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "| `PRACTICED_AT_EVENT` (Principle → Event; retired by PR 5) | ✓ / ✓ ⁴ | ✗ / ✗ | none; the live graph held no edge of the type |": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "2. The task page's list names `INFORMED_BY_PRINCIPLE`, a type no task writes, instead of": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "4. On 2026-10-04 declared principle → event on the principle and as incoming `practiced_habits` on": {
            "practiced_habits": Allow(_links_arc)
        },
        "both views, the event row's `practiced_habits` and the `EventCrossContext` union.": {
            "practiced_habits": Allow(_links_arc)
        },
        "| Principle → Goal | `GUIDES_GOAL` | 2 |": {"GUIDES_GOAL": Allow(_links_arc)},
        "| Task → Goal | `FULFILLS_GOAL` | 2 |": {"FULFILLS_GOAL": Allow(_links_arc)},
        "No `CONTRIBUTES_TO_GOAL`, `CELEBRATES_GOAL`, `AFFECTS_GOAL`, `PRACTICED_AT_EVENT` or choice edge": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "PR 4's census (2026-10-06) found two `FULFILLS_GOAL` edges, `task.three-moments-values` and": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "tracker rows keyed `FULFILLS_GOAL|outgoing|goal.self-reflection-beginner`; no Edge-file row, no": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "- **Content vault:** six files author a retiring type through frontmatter. `FULFILLS_GOAL`": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "(`connections.aligned_with_principle`) and one PathStep file (`principle_uids`). `GUIDES_GOAL`": {
            "GUIDES_GOAL": Allow(_links_arc)
        },
        "statements (`user_context_queries.py`: `PRACTICED_AT_EVENT` until PR 5 deleted the event row's": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "habit → event read; `FULFILLS_GOAL` until PR 4 re-pointed": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "the task and goal rows to `CONTRIBUTES_TO_GOAL` and deleted the habit's arm; `GUIDES_GOAL` until": {
            "GUIDES_GOAL": Allow(_links_arc)
        },
        "column, not the type, so `git grep -w FULFILLS_GOAL` misses them; PR 4 deleted both with the": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "- The page lists' five nonexistent edge names; the task page's `INFORMED_BY_PRINCIPLE`; the habit": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "but choices write `INFORMED_BY_PRINCIPLE` — **PR 3** (fixed: it reads": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "- The user-context statement reads a habit's `FULFILLS_GOAL`, which nothing writes — **PR 4**": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "- The goal's shared-neighbour `related_goals` walks `FULFILLS_GOAL` and `SUPPORTS_GOAL` out of the": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "- The goal-cancel guard counted open tasks over `FULFILLS_GOAL` only, and its open set left out": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "| 2 | Principle → goal: `SUPPORTS_GOAL` with the importance level; label-split goal views; retire `GUIDES_GOAL`, and `GUIDED_BY_PRINCIPLE` between Activities (its enum member stays with the PathStep's use while O2 is deferred) | A link made at any door shows on both pages; the live pairs migrated (four edges become two) and shown from both ends; the gaps list shrinks | merged #1504, 2026-10-05; the stored-edge migration and the vault edits (R9) ran 2026-10-05 (four edges became two) |": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| 3 | Principle → choice: `INFORMS_CHOICE`; label-split choice views; retire `GUIDES_CHOICE` / `INFORMED_BY_PRINCIPLE` | As PR 2, for choices | merged #1505, 2026-10-05; the stored-edge migration ran 2026-10-05 on the founder's go (nothing to re-type) |": {
            "GUIDES_CHOICE": Allow(_links_arc),
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc),
        },
        "| 4 | \"Contributes\": tasks serve several goals through `CONTRIBUTES_TO_GOAL`; retire `FULFILLS_GOAL` and settle `Task.fulfills_goal_uid` (O3); the task form's goal picker; the goal's progress counts contributing tasks AND events, cancelled ones left out (R11; the rest of O1 first) | A task linked to two goals counts toward both; a completed contributing event moves the goal's progress; cancelling a completed event, or a goal's last contribution, updates the stored tally (to 0/0 for the last); every membership change recomputes (closes the goal-tally case file); the gaps list shrinks | merged #1507, 2026-10-06; the stored-edge migration and the vault edits (R9) ran 2026-10-06 on the founder's go (two edges re-typed, two columns and one template field moved, two tracker rows rewritten) |": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "| 5 | The remaining views: the goal sees choices (affects) and events (celebrates) apart (contributing events shipped in PR 4); event ↔ principle is one link (retire `PRACTICED_AT_EVENT` and the event's `practiced_habits`); the habit names `REINFORCES_HABIT` from events \"events where this habit is practiced\"; the views still sharing an edge type split by source label (the habit's `REINFORCES_HABIT` views, the principle's `embodying_habits`, the event's `scheduled_by_choices`); a task update writes `ALIGNED_WITH_PRINCIPLE` edges instead of a node property | PR 1's known-gaps list is empty | merged #1508, 2026-10-08; nothing stored to migrate (the read-only guard ran live 2026-10-08: no edge, tracker row or property of either retired shape); no vault edit needed |": {
            "PRACTICED_AT_EVENT": Allow(_links_arc),
            "practiced_habits": Allow(_links_arc),
        },
        "Retire `GUIDES_GOAL` whole: its enum member, registry definitions, `GRAPH_CONTRACT.yaml` rows,": {
            "GUIDES_GOAL": Allow(_links_arc)
        },
        "Add `GUIDES_GOAL` to `scripts/health/stale_names.py` (not `GUIDED_BY_PRINCIPLE`, which stays live for": {
            "GUIDES_GOAL": Allow(_links_arc),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "As PR 2, with `INFORMS_CHOICE` and the choice's views, retiring `GUIDES_CHOICE` and": {
            "GUIDES_CHOICE": Allow(_links_arc)
        },
        "`INFORMED_BY_PRINCIPLE`. The choice-alignment metric, `ChoiceCrossContext` and the": {
            "INFORMED_BY_PRINCIPLE": Allow(_links_arc)
        },
        "Tasks link to any number of goals through `CONTRIBUTES_TO_GOAL`. `FULFILLS_GOAL` retires, with": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "over `FULFILLS_GOAL` only (`cross_domain_backend.py`) and must count open contributions (the kickoff": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "`related_goals` definition names `FULFILLS_GOAL` as its placeholder type and as an intermediate edge.": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "`FULFILLS_GOAL`.": {"FULFILLS_GOAL": Allow(_links_arc)},
        "- **Defects.** Fixed: the user context's habit `FULFILLS_GOAL` arm (deleted) and its task row (one": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "`EventsSearchService.get_for_goal` and the dead helpers that named `FULFILLS_GOAL` (deleted).": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "contributing events PR 4 added. Event ↔ principle is `DEMONSTRATES_PRINCIPLE` alone: `PRACTICED_AT_EVENT` and the": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "event's `practiced_habits` retire, and the principle names the edge \"events where this principle is": {
            "practiced_habits": Allow(_links_arc)
        },
        "- **Event ↔ principle is one `DEMONSTRATES_PRINCIPLE`.** `PRACTICED_AT_EVENT` retires whole: the": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "enum member, both registry views (the event's `practiced_habits`, the principle's view of it),": {
            "practiced_habits": Allow(_links_arc)
        },
        "the user-context event row's `practiced_habits` (a habit → event read), `EventCrossContext`'s": {
            "practiced_habits": Allow(_links_arc)
        },
        "- **Migration.** The live graph has nothing to convert (no `PRACTICED_AT_EVENT` edge, no node": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "`PRACTICED_AT_EVENT` edge, Edge-file tracker row naming it, `authored_edges` key starting": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "`PRACTICED_AT_EVENT|`, or node carrying `aligned_principle_uids`, and 0 otherwise.": {
            "PRACTICED_AT_EVENT": Allow(_links_arc)
        },
        "[The PathStep's `GUIDED_BY_PRINCIPLE` (O2)](pathstep-guided-by-principle.md),": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "but not the goal-side one (`GUIDED_BY_PRINCIPLE`).": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "moved to its own case file, [The PathStep's `GUIDED_BY_PRINCIPLE` (O2)](pathstep-guided-by-principle.md).": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "- **O2 — The PathStep's `GUIDED_BY_PRINCIPLE` (PR 2).** The type also has a curriculum source: a": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "| Goal → Principle | `GUIDED_BY_PRINCIPLE` | 2 |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "| PathStep → Principle | `GUIDED_BY_PRINCIPLE` | 1 |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "(`connections.fulfills_goal`): two task files. `GUIDED_BY_PRINCIPLE`: one goal file": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`@context(goal) @link(principle:…)`, which writes `GUIDED_BY_PRINCIPLE` through the DSL.": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`connections.aligned_with_principle` (`GUIDED_BY_PRINCIPLE`) in PR 2, and the choice's": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "| close | ADR-090 marked implemented; this document to `done/` (docs only) | Every retired type reads 0 in the live graph and in live code (`GUIDED_BY_PRINCIPLE`: between Activities; wholly only if O2, deferred, moves the PathStep's use) | merged 2026-10-08; verified live 2026-10-08: 0 edges of the five retired types (none left in the type catalog), 0 `Task.fulfills_goal_uid` / `aligned_principle_uids` / `TaskTemplate.fulfills_goal_template_uid`, 0 tracker keys or Edge-file rows; `GUIDED_BY_PRINCIPLE` one PathStep edge; both vaults 0 hits; live code: only `stale_names.py` and the migration scripts. O2, the R8 follow-ons and the 27 registered residuals each got a live case file |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates, hits=2)
        },
        "`GUIDED_BY_PRINCIPLE` (a task's principle edge is `ALIGNED_WITH_PRINCIPLE`) and `ADVANCES_GOAL` (an": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "docs that name it. Retire the goal's use of `GUIDED_BY_PRINCIPLE`: the goal's definition, its": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`alignment_strength`. `GUIDED_BY_PRINCIPLE` is matched only where the source is a Goal. The": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`_TraversalMixin.get_batch_cross_domain_context` and the retired type's string in": {
            "get_batch_cross_domain_context": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/goal-progress-reads-an-unwritten-edge.md": {
        "| Task → Goal | `(Task)-[:FULFILLS_GOAL]->(Goal)` — `GOALS_CONFIG` `contributing_tasks`, incoming; dual-written with `Task.fulfills_goal_uid` on every door (#1260) | `(Goal)-[:SUPPORTS_GOAL]->(Task)` — **wrong relationship type** *and* wrong direction |": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "`SUPPORTS_GOAL` is the Habit→Goal edge. `FULFILLS_GOAL` is the Task→Goal edge. The readers use the": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "2. Rewrite the four readers: `(Task)-[:FULFILLS_GOAL]->(Goal)` for the task paths,": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "puts the activity on the left: `(Task)-[:FULFILLS_GOAL]->(Goal)` for `find_linked_goals_for_task`": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "shape. The graph held 2 `(habit)-[:SUPPORTS_GOAL]->(goal)` and 2 `(task)-[:FULFILLS_GOAL]->(goal)`": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
    },
    "docs/roadmap/done/goal-progress-recompute-lost-update.md": {
        "on it here. Either delete it, since the `FULFILLS_GOAL` link already says the task counts, or": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "counts `FULFILLS_GOAL` tasks with `coalesce(task.completion_updates_goal, true)`, so a link counts": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "unless its task opts out. The default flipped to `True` on `Task`, `TaskDTO`, `TaskTemplate`,": {
            "TaskDTO": Allow(_dto_done_record)
        },
        "`TaskTemplateDTO` and `TaskTemplateCreateRequest`. The generator's now-redundant `= True` is gone,": {
            "TaskTemplateDTO": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/goal-tally-membership-changes.md": {
        "subscriber. That needs a new event, and a census of every writer of `FULFILLS_GOAL` and of the": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
    },
    "docs/roadmap/done/habit-event-scheduler-dead-goal-stamp.md": {
        "not count Event edges (`GOALS_CONFIG` tallies Task `FULFILLS_GOAL` and Habit `SUPPORTS_GOAL`": {
            "FULFILLS_GOAL": Allow(_links_arc)
        },
        "`event.fulfills_goal_uid = <first linked goal>` under a `# type: ignore[attr-defined]`. `EventDTO`": {
            "EventDTO": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/pathstep-guided-by-principle.md": {
        'title: "The PathStep\'s `GUIDED_BY_PRINCIPLE` (O2)"': {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        'check: "`git grep -nw GUIDED_BY_PRINCIPLE -- core adapters` hits only the enum member, PS_CONFIG\'s one definition and `ps_intelligence_backend.py`; live: MATCH (a)-[r:GUIDED_BY_PRINCIPLE]->(b) RETURN labels(a), count(r) — PathStep sources only"': {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "# The PathStep's `GUIDED_BY_PRINCIPLE` (O2)": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "step's principles and choices go with its other four instance channels: `GUIDED_BY_PRINCIPLE`": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "types from the links between Activities; `GUIDED_BY_PRINCIPLE` is the one that also has a source": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "- **The PathStep's use stays, whole.** `RelationshipName.GUIDED_BY_PRINCIPLE`": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "fewer\". If the PathStep's use moves, `GUIDED_BY_PRINCIPLE` retires outright — enum member,": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
    },
    "docs/roadmap/context-retriever-write-only-fields.md": {
        "> `event_uids`, `principle_uids` and their siblings, and the `BUILDS_HABIT` / `ASSIGNS_TASK` /": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
        },
        "> `SCHEDULES_EVENT` / `GUIDED_BY_PRINCIPLE` edges from a step, are retired. The rich context's": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "crashes). The real edges are `SCHEDULES_EVENT` and `GUIDED_BY_PRINCIPLE`; searching for": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        '| **principles** | `GUIDED_BY_PRINCIPLE`, key `principles`, `yaml_field_path="principle_uids"` | ✅ counted by `fetch_practice_counts` | ✗ indirect only |': {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "traverses all six channels** — `BUILDS_HABIT`, `ASSIGNS_TASK`, `SCHEDULES_EVENT`, `SUPPORTS_GOAL`,": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
        },
        "`GUIDED_BY_PRINCIPLE`, `INFORMS_CHOICE` — and returns per-domain counts. So the edges and the": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "| **Vault-authored** | direct edge — `BUILDS_HABIT` / `SCHEDULES_EVENT` / `GUIDED_BY_PRINCIPLE`, written from Edge-YAML via `yaml_field_path` (`habit_uids`, `principle_uids`, …) | habits + tasks only |": {
            "BUILDS_HABIT": Allow(_step_templates),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| `(:PathStep)-[:BUILDS_HABIT\\|ASSIGNS_TASK\\|SCHEDULES_EVENT\\|GUIDED_BY_PRINCIPLE\\|SUPPORTS_GOAL\\|INFORMS_CHOICE]->()` | **0** |": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| edge in graph | `(ps.self-management.managing-your-reactions)-[:BUILDS_HABIT]->(habit.pause-and-name)` ✅ |": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "exercised. The table above becomes `BUILDS_HABIT` **1**; every other channel is still 0.": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "| the MEGA-QUERY projection has **no owner predicate** | `user_context_queries.py:829` — `OPTIONAL MATCH (ps)-[:BUILDS_HABIT]->(ps_habit:Habit)` |": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "| `habit_uids` | `BUILDS_HABIT` | `:Entity` ← **the one tested** |": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "| `task_uids` | `ASSIGNS_TASK` | `:Task` |": {"ASSIGNS_TASK": Allow(_step_templates)},
        "| `principle_uids` | `GUIDED_BY_PRINCIPLE` | `:Principle` |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "sound for both permissive (`:Entity`) and strict (`:Event`) targets. Graph now: `BUILDS_HABIT` 1,": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        'a reaction and observing it"*). Ingested single-file; `GUIDED_BY_PRINCIPLE` edge landed against': {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "`:Event`, `:Principle`. Graph: `BUILDS_HABIT` 1, `SCHEDULES_EVENT` 1, `GUIDED_BY_PRINCIPLE` 1.": {
            "BUILDS_HABIT": Allow(_step_templates),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
        "| `BUILDS_HABIT` | **`:Entity`** — any entity at all | **`:Habit`** (`user_context_queries.py:829`) | ⚠️ **mismatch** |": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "| `ASSIGNS_TASK` | `:Task` | `:Task` (`:843`) | agree |": {
            "ASSIGNS_TASK": Allow(_step_templates)
        },
        "| `GUIDED_BY_PRINCIPLE` | `:Principle` | *(no reader yet)* | — |": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "So `habit_uids: [task.something]` — a typo or a wrong-type paste — **creates a `BUILDS_HABIT`": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "`BUILDS_HABIT`'s declared target from `Entity` to `Habit` so writer and reader agree and the": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
        "`GUIDED_BY_PRINCIPLE`, so it needs exactly what events needs: projection + bundle fetch. Both": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "*(Retained for context: every `BUILDS_HABIT` / `SCHEDULES_EVENT` occurrence in `core/services/`": {
            "BUILDS_HABIT": Allow(_step_templates)
        },
    },
    "docs/decisions/ADR-091-one-door-for-curriculum.md": {
        "rich context's `practice_habits` / `practice_tasks`). `BUILDS_HABIT`, `ASSIGNS_TASK` and": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
        },
        "`GUIDED_BY_PRINCIPLE` left the enum; `SCHEDULES_EVENT`, `SUPPORTS_GOAL` and `INFORMS_CHOICE` keep": {
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates)
        },
        "| 2026-11-24 | Mike + Claude Code | S2 amended: curriculum names nothing a person owns — a step names Activities at the template grain only; its six instance channels and `BUILDS_HABIT` / `ASSIGNS_TASK` / `GUIDED_BY_PRINCIPLE` are gone | 1.11 |": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
            "GUIDED_BY_PRINCIPLE": Allow(_step_templates),
        },
    },
    "docs/decisions/ADR-085-ownership-read-enforcement-contract.md": {
        "| G2 | MEGA-QUERY nested projections | `adapters/persistence/neo4j/user_context_queries.py:829` (and sibling prereq projections `:816/:827`) project PS-linked Habits with no owner predicate — vs `:1104`/`:1134` which carry `user_uid = user.uid` | Re-tie the projection to the anchored user (`user_uid = user.uid`, the sibling shape) — an anchor-escape fix inside a self-anchored read (§4), not a new predicate home. *Closure truth-up (PR-3): the user-owned escapes were the `BUILDS_HABIT` (`:829`) and `ASSIGNS_TASK` (`:843`) projections — both re-tied. The `:816`/`:827` prereq projections target ownerless PathSteps (shared curriculum), so no owner predicate applies there by design.* |": {
            "ASSIGNS_TASK": Allow(_step_templates),
            "BUILDS_HABIT": Allow(_step_templates),
        },
    },
    "docs/decisions/ADR-083-qwen-bge-end-state-commitment.md": {
        "factory default aligned to `DEFAULT_CHAT_MODEL` (since renamed `LLMDefaults.CHAT_MODEL`; was a": {
            "DEFAULT_CHAT_MODEL": Allow(_adr083)
        },
    },
    "docs/decisions/ADR-024-base-intelligence-service-migration.md": {
        "- `_to_domain_model(dto_or_dict, dto_class, model_class)` - DTO/dict conversion": {
            "dto_class": Allow(_dto_adr_record)
        },
        "self.orchestrator = GraphContextOrchestrator[Task, TaskDTO](": {
            "TaskDTO": Allow(_dto_adr_record)
        },
        "dto_class=TaskDTO,": {
            "TaskDTO": Allow(_dto_adr_record),
            "dto_class": Allow(_dto_adr_record),
        },
    },
    "docs/decisions/ADR-025-service-consolidation-patterns.md": {
        "1. **BaseService class attribute repetition** (~626 lines): 18 class attributes (`_dto_class`, `_model_class`, `_search_fields`, etc.) repeated across 10+ domain services": {
            "dto_class": Allow(_dto_adr_record)
        },
        "dto_class=TaskDTO,": {
            "TaskDTO": Allow(_dto_adr_record),
            "dto_class": Allow(_dto_adr_record),
        },
    },
    "docs/decisions/ADR-031-baseservice-mixin-decomposition.md": {
        "ConversionHelpersMixin[T],         # DTO conversion, result handling": {
            "ConversionHelpersMixin": Allow(_dto_adr_record)
        },
        "conversion_helpers_mixin.py       # ~150 lines": {
            "conversion_helpers_mixin": Allow(_dto_adr_record)
        },
        "| `ConversionHelpersMixin` | `_to_domain_model`, `_records_to_domain_models`, `_ensure_exists` | DTO conversion, result handling |": {
            "ConversionHelpersMixin": Allow(_dto_adr_record)
        },
        "_dto_class: type[DTOProtocol] | None": {
            "DTOProtocol": Allow(_dto_adr_record),
            "dto_class": Allow(_dto_adr_record),
        },
        "- `context_operations_mixin.py`: Changed fallback to fail-fast when `_dto_class` not configured": {
            "dto_class": Allow(_dto_adr_record)
        },
        "_dto_class = TaskDTO": {
            "TaskDTO": Allow(_dto_adr_record),
            "dto_class": Allow(_dto_adr_record),
        },
    },
    "docs/decisions/ADR-037-embedding-infrastructure-separation.md": {
        "TaskDTO.__init__() got an unexpected keyword argument 'embedding'": {
            "TaskDTO": Allow(_dto_adr_record)
        },
        "GoalDTO.__init__() got an unexpected keyword argument 'embedding'": {
            "GoalDTO": Allow(_dto_adr_record)
        },
        "### Generic Filtering in `dto_from_dict`": {"dto_from_dict": Allow(_dto_adr_record)},
        "# /core/models/dto_helpers.py, dto_from_dict": {
            "dto_from_dict": Allow(_dto_adr_record),
            "dto_helpers": Allow(_dto_adr_record),
        },
        "1. **Tasks** - `TaskDTO.from_dict()`": {"TaskDTO": Allow(_dto_adr_record)},
        "2. **Goals** - `GoalDTO.from_dict()`": {"GoalDTO": Allow(_dto_adr_record)},
        "3. **Habits** - `HabitDTO.from_dict()`": {"HabitDTO": Allow(_dto_adr_record)},
        "4. **Events** - `EventDTO.from_dict()`": {"EventDTO": Allow(_dto_adr_record)},
        "5. **Choices** - `ChoiceDTO.from_dict()` (migrated from manual filtering)": {
            "ChoiceDTO": Allow(_dto_adr_record)
        },
        "6. **Principles** - `PrincipleDTO.from_dict()`": {"PrincipleDTO": Allow(_dto_adr_record)},
        "7. **KU** - `CurriculumDTO.from_dict()` *(was KuDTO, deleted 2026-02-23)*": {
            "CurriculumDTO": Allow(_dto_adr_record)
        },
        "return dto_from_dict(": {"dto_from_dict": Allow(_dto_adr_record)},
        "**Result:** Reduced from 60+ lines (manual filtering) to automatic filtering in `dto_from_dict`.": {
            "dto_from_dict": Allow(_dto_adr_record)
        },
        "- **DTO Helpers:** `/core/models/dto_helpers.py` <!-- historical -->": {
            "dto_helpers": Allow(_dto_adr_record)
        },
        "- **2026-02-01:** Accepted - Generic filtering implemented in `dto_from_dict`": {
            "dto_from_dict": Allow(_dto_adr_record)
        },
    },
    "docs/decisions/ADR-065-functional-inference-contract.md": {
        "`TaskDTO` instances **in place**. Both `enhance_task_dto_with_inference` and": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "`enhance_task_dto_with_advanced_inference` accepted a `TaskDTO`, set": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "All now accept `Task | TaskDTO` (they read content, they don't write": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "`Result[TaskDTO]`. No method mutates its input.": {"TaskDTO": Allow(_dto_adr065)},
        "Leave `enhance_*` returning `Result[TaskDTO]` after in-place mutation; add a": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "Have inference return `Result[TaskDTO]` containing a freshly-constructed DTO": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "- `TaskDTO` is **not** deleted by this ADR. It remains the persistence": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "intelligence no longer mutates it. A future ADR may revisit `TaskDTO`'s": {
            "TaskDTO": Allow(_dto_adr065)
        },
        "PR. Test mocks that returned `Result.ok(TaskDTO)` were updated to return": {
            "TaskDTO": Allow(_dto_adr065)
        },
    },
    "docs/decisions/ADR-067-dependency-upgrade-policy.md": {
        '`Result[list["TaskDTO"]]`, evaluates to a `ForwardRef` inside a real object and was inert.': {
            "TaskDTO": Allow(_dto_adr067)
        },
    },
    "docs/decisions/ADR-092-one-model-one-reader.md": {
        "An entity in SKUEL is declared twice. `Task` is a frozen dataclass. `TaskDTO` is a mutable twin": {
            "TaskDTO": Allow(_dto_adr092)
        },
        "and their three bases (`EntityDTO`, `UserOwnedDTO`, `CurriculumDTO`) are deleted, with everything": {
            "CurriculumDTO": Allow(_dto_adr092),
            "EntityDTO": Allow(_dto_adr092),
            "UserOwnedDTO": Allow(_dto_adr092),
        },
        "that exists only for them: `from_dto` and `to_dto` on every model, the DTO converters, `dto_class`": {
            "dto_class": Allow(_dto_adr092)
        },
        "on `DomainConfig` and wherever else it is carried, and `DTOProtocol`.": {
            "DTOProtocol": Allow(_dto_adr092)
        },
        "removes the fifth declaration, `TaskDTO`, and leaves the rest.": {
            "TaskDTO": Allow(_dto_adr092)
        },
        "property map today (`_insight_from_node`, `_turn_from_props`). The stage that takes the row": {
            "_insight_from_node": Allow(_dto_adr092)
        },
        "- ✅ About 4,000 lines leave with the tier, plus the conversions, `dto_class` and the tests that": {
            "dto_class": Allow(_dto_adr092)
        },
    },
    "docs/domains/choices.md": {
        "- The facade door hand-listed fields onto `ChoiceDTO.create_choice`, which takes": {
            "ChoiceDTO": Allow(_dto_choices_history)
        },
    },
    "docs/investigations/PROTOCOL_MIXIN_ALIGNMENT_SOLUTIONS.md": {
        "# In ConversionOperations protocol": {"ConversionOperations": Allow(_dto_investigation)},
        "class ConversionOperations(Protocol[T]):": {
            "ConversionOperations": Allow(_dto_investigation, hits=2)
        },
        "# In ConversionHelpersMixin implementation": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "class ConversionHelpersMixin[B, T]:": {
            "ConversionHelpersMixin": Allow(_dto_investigation, hits=2)
        },
        "# At the bottom of each mixin file (e.g., conversion_helpers_mixin.py)": {
            "conversion_helpers_mixin": Allow(_dto_investigation)
        },
        "from core.ports.base_service_interface import ConversionOperations": {
            "ConversionOperations": Allow(_dto_investigation, hits=4)
        },
        "_check_protocol: type[ConversionOperations[Any]] = ConversionHelpersMixin": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "- The type checker verifies `ConversionHelpersMixin` structurally satisfies `ConversionOperations`": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "class ConversionHelpersMixin(ConversionOperations[T]):": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        '"""Now MUST satisfy ConversionOperations protocol."""': {
            "ConversionOperations": Allow(_dto_investigation)
        },
        "# conversion_helpers_mixin.pyi (auto-generated)": {
            "conversion_helpers_mixin": Allow(_dto_investigation)
        },
        "class ConversionHelpersMixin(Protocol[T]):": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        '"""Verify ConversionHelpersMixin satisfies ConversionOperations."""': {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "from core.services.mixins import ConversionHelpersMixin": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "protocol_methods = [m for m in dir(ConversionOperations) if not m.startswith('_')]": {
            "ConversionOperations": Allow(_dto_investigation)
        },
        "assert hasattr(ConversionHelpersMixin, method_name), \\": {  # skuel-lint: disable=SKUEL011 -- a doc line in a string key, not a call
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        'f"ConversionHelpersMixin missing {method_name} from protocol"': {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "protocol_sig = inspect.signature(getattr(ConversionOperations, method_name))": {
            "ConversionOperations": Allow(_dto_investigation)
        },
        "mixin_sig = inspect.signature(getattr(ConversionHelpersMixin, method_name))": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "class ConversionHelpersMixin:": {"ConversionHelpersMixin": Allow(_dto_investigation)},
        "# Type checker automatically verifies ConversionHelpersMixin": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "# satisfies ConversionOperations!": {"ConversionOperations": Allow(_dto_investigation)},
        "def process(converter: ConversionOperations[Task]):": {
            "ConversionOperations": Allow(_dto_investigation)
        },
        "# This is VALID even though ConversionHelpersMixin doesn't inherit": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "process(ConversionHelpersMixin())  # ✓ Type-safe!": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "# core/services/mixins/conversion_helpers_mixin.py": {
            "conversion_helpers_mixin": Allow(_dto_investigation, hits=2)
        },
        "# This block ensures signatures stay in sync with ConversionOperations protocol": {
            "ConversionOperations": Allow(_dto_investigation)
        },
        "_: type[ConversionOperations[Any]] = ConversionHelpersMixin": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "(ConversionHelpersMixin, ConversionOperations),": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "- ConversionHelpersMixin → ConversionOperations": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "class ConversionHelpersMixin[B: BackendOperations, T: DomainModelProtocol]:": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "return _from_domain_model_fn(model, self._dto_class)": {
            "dto_class": Allow(_dto_investigation)
        },
        "# This block ensures ConversionHelpersMixin stays in sync with": {
            "ConversionHelpersMixin": Allow(_dto_investigation)
        },
        "# ConversionOperations protocol. Any signature mismatch will cause": {
            "ConversionOperations": Allow(_dto_investigation)
        },
        "# To verify: uv run mypy core/services/mixins/conversion_helpers_mixin.py": {
            "conversion_helpers_mixin": Allow(_dto_investigation)
        },
        "_protocol_check: type[ConversionOperations[Any]] = ConversionHelpersMixin  # type: ignore[type-arg]": {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        "ConversionHelpersMixin,": {"ConversionHelpersMixin": Allow(_dto_investigation)},
        "ConversionOperations,": {"ConversionOperations": Allow(_dto_investigation)},
        '("Conversion", ConversionHelpersMixin, ConversionOperations),': {
            "ConversionHelpersMixin": Allow(_dto_investigation),
            "ConversionOperations": Allow(_dto_investigation),
        },
        '"conversion_helpers_mixin.py",': {"conversion_helpers_mixin": Allow(_dto_investigation)},
    },
    "docs/migrations/BASESERVICE_IMPROVEMENTS_2026-01-29.md": {
        "- Added `_ensure_configured_for_search()` method to SearchOperationsMixin": {
            "_ensure_configured_for_search": Allow(_dto_migration)
        },
        "- Warns if search-enabled services lack `dto_class`/`model_class`": {
            "dto_class": Allow(_dto_migration)
        },
        "- `ConversionHelpersMixin` - Foundational (no dependencies)": {
            "ConversionHelpersMixin": Allow(_dto_migration)
        },
        "- `/core/services/mixins/conversion_helpers_mixin.py`": {
            "conversion_helpers_mixin": Allow(_dto_migration)
        },
        "- `dto_class` property (replaces direct `_dto_class` access)": {
            "dto_class": Allow(_dto_migration, hits=2)
        },
        "- All 8 methods call `_ensure_configured_for_search()`": {
            "_ensure_configured_for_search": Allow(_dto_migration)
        },
        "- `/core/services/mixins/conversion_helpers_mixin.py` - Documented dependencies": {
            "conversion_helpers_mixin": Allow(_dto_migration)
        },
    },
    "docs/migrations/EMBEDDING_INFRASTRUCTURE_ALIGNMENT_2026-02-01.md": {
        "TaskDTO.__init__() got an unexpected keyword argument 'embedding'": {
            "TaskDTO": Allow(_dto_migration)
        },
        "GoalDTO.__init__() got an unexpected keyword argument 'embedding'": {
            "GoalDTO": Allow(_dto_migration)
        },
        "- Consistent across all domains using `dto_from_dict`": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "All use `dto_from_dict` with automatic filtering:": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "- Migrated to generic `dto_from_dict` for consistency": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "| **KU** | ✅ Aligned | Migrated to `dto_from_dict` |": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "### 1. Generic Filtering in `dto_from_dict`": {"dto_from_dict": Allow(_dto_migration)},
        "**File:** `core/models/dto_helpers.py` (line 591)": {"dto_helpers": Allow(_dto_migration)},
        "return dto_from_dict(": {"dto_from_dict": Allow(_dto_migration, hits=2)},
        'parse_datetime_fields(data, ["created_at", "updated_at"])': {
            "parse_datetime_fields": Allow(_dto_migration)
        },
        'parse_enum_field(data, "domain", Domain)': {"parse_enum_field": Allow(_dto_migration)},
        'ensure_list_fields(data, ["tags", "semantic_links"])': {
            "ensure_list_fields": Allow(_dto_migration)
        },
        "- `core/models/dto_helpers.py` - Added detailed architectural comment": {
            "dto_helpers": Allow(_dto_migration)
        },
        "**New Test:** `tests/unit/test_dto_from_dict_embedding_filter.py`": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "uv run pytest tests/unit/test_dto_from_dict_embedding_filter.py -v": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "- **After:** Generic filtering in `dto_from_dict` (15 lines)": {
            "dto_from_dict": Allow(_dto_migration)
        },
        "- **DTO Helpers:** `/core/models/dto_helpers.py`": {"dto_helpers": Allow(_dto_migration)},
        "1. ✅ Implemented generic filtering in `dto_from_dict`": {
            "dto_from_dict": Allow(_dto_migration)
        },
    },
    "docs/migrations/PROTOCOL_MIXIN_ALIGNMENT_COMPLETE_2026-01-29.md": {
        "- `_to_domain_model()`: Added `dto_class` and `model_class` parameters": {
            "dto_class": Allow(_dto_migration)
        },
        "- `_to_domain_models()`: Added `dto_class` and `model_class` parameters": {
            "dto_class": Allow(_dto_migration)
        },
        "- `_from_domain_model()`: Added `dto_class` parameter": {
            "dto_class": Allow(_dto_migration)
        },
        "- `traverse()`: Updated to `start_uid, rel_pattern, max_depth, include_properties`": {
            "include_properties": Allow(_dto_migration)
        },
        "1. ✅ `core/services/mixins/conversion_helpers_mixin.py`": {
            "conversion_helpers_mixin": Allow(_dto_migration)
        },
        "uv run mypy core/services/mixins/conversion_helpers_mixin.py": {
            "conversion_helpers_mixin": Allow(_dto_migration)
        },
        "# Example: Check ConversionOperations": {"ConversionOperations": Allow(_dto_migration)},
        "- ✅ `core/services/mixins/conversion_helpers_mixin.py` - Added TYPE_CHECKING block": {
            "conversion_helpers_mixin": Allow(_dto_migration)
        },
    },
    "docs/roadmap/done/activity-templates-vault-door.md": {
        "`jsonable_to_offset` already accepts a dict **or** a JSON string, and `to_dict` stores": {
            "jsonable_to_offset": Allow(_dto_done_record)
        },
        "`jsonable_to_offset` accepts a JSON string — so `due_offset: {days: 7}` round-trips today with no": {
            "jsonable_to_offset": Allow(_dto_done_record)
        },
        "jsonable_to_offset('{\"days\": 7}')            # RelativeOffset(days=7, hours=0, minutes=0)": {
            "jsonable_to_offset": Allow(_dto_done_record)
        },
        "`jsonable_to_offset` raise inside the reader.": {
            "jsonable_to_offset": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/backend-typing-follow-on.md": {
        "`dto_class`/`model_class` — the relationship tuples were computed at every": {
            "dto_class": Allow(_dto_done_record)
        },
        "`BaseService.__init__` syncs it onto the instance (like `_dto_class`), both": {
            "dto_class": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/done/py314-annotation-sweeps.md": {
        '`Result["FT"]` / `Result[list["TaskDTO"]]`, evaluates to a `ForwardRef` inside a real object': {
            "TaskDTO": Allow(_dto_done_record)
        },
        "`TaskDTO`/`EventDTO` in `orchestration_routes` — all made runtime imports. Re-run of the twelve:": {
            "EventDTO": Allow(_dto_done_record),
            "TaskDTO": Allow(_dto_done_record),
        },
    },
    "docs/roadmap/done/substance-write-grain.md": {
        "(`core/models/ku/ku.py:38`) — no `times_*` fields, no `is_well_practiced()`, and `KuDTO` drops": {
            "KuDTO": Allow(_dto_done_record)
        },
    },
    "docs/roadmap/hub-methods-residuals.md": {
        "3. ~~**`get_model_from_rich_context(…, EventDTO, Event)` cannot hydrate a rich event.**": {
            "EventDTO": Allow(_dto_hub_residual)
        },
    },
    "docs/roadmap/done/utc-instants-arc.md": {
        "and `ingestion/status_transitions._as_datetime` treat it as UTC (the last two also strip an aware": {
            "_as_datetime": Allow(_dto_utc_arc)
        },
        "the default in five places — `User` (`user.py`), `UserPreferencesDTO` and its `from_dict`": {
            "UserPreferencesDTO": Allow(_dto_utc_arc)
        },
        "`when`, a calendar item's `start_time`) and the coercions of a date field (`dto_helpers`, the": {
            "dto_helpers": Allow(_dto_utc_arc)
        },
        "mapper, `status_transitions._as_date`).": {"_as_date": Allow(_dto_utc_arc)},
        "`status_transitions._as_datetime` now reads an offset-bearing value onto the stored clock, the": {
            "_as_datetime": Allow(_dto_utc_arc)
        },
        "`_parse_progress_date`, `_model_clock`, `status_transitions._as_datetime`) collapse onto `as_utc`.": {
            "_as_datetime": Allow(_dto_utc_arc)
        },
        "`_spawn_orchestrator._model_clock` is `as_stored_clock`. `status_transitions._as_datetime` is": {
            "_as_datetime": Allow(_dto_utc_arc)
        },
    },
    "docs/roadmap/done/dto-tier-retirement.md": {
        "duplication: `due_date` is declared in `Task`, `TaskDTO`, `TaskCreateRequest`, `TaskUpdateRequest`": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "| 4 | **The rich context holds models.** `UserContextQueryExecutor` reads every item of the nine `entities_rich` kinds (the six activities, `learning_paths`, `path_steps`, and the `ku` window's Kus through the knowledge rows) as its model; a node the mapper refuses is in no list and is named in `UserContext.unread_rich_nodes`. Readers move from `entity[\"x\"]` to `entity.x`. The Askesis step read (`askesis/context_retriever.py`, a `PathStepDTO.from_dict` over the step's rich-context map) moves with them. The `ku` list holds only Kus the knowledge statement read (see Constraints) | the last conversion, the last direct `from_dict` in `core/`, `dto_converters.py` | readers see enums and dates, not strings; five model defaults and the unread nodes ([§ Stage 4's census](#stage-4s-census)) | 31 source files, 42 test files | ✅ #1840 |": {
            "PathStepDTO": Allow(_dto_ledger),
            "dto_converters": Allow(_dto_ledger),
        },
        "| 6a | **Production stops naming the tier.** `dto_class` leaves `DomainConfig` and its two factories, the 16 relationship configs, and every service, mixin and infrastructure helper that carried it, with `get_user_items_in_range_base`'s two unread class parameters. `ConversionHelpersMixin` and `ConversionOperations` go; the `user_uid` check they held moves, unchanged, into `CrudOperationsMixin`. The refusals that outlived their conversions go: `_ensure_configured_for_search`, `_ensure_conversion_classes` and `TimeQueryMixin`'s four. `DTOProtocol`, `DomainModelClassProtocol` and the `KnowledgeUnitDTO` alias go. The demo builds a `Task`, and every test fixture outside the tier's own tests that built a model through its DTO builds the model | the tier's names in 34 production files and 4 model files, and in 32 of the 65 test files that named it ([§ Stage 6's census](#stage-6s-census)) | none for a door or a page: each of the 46 `BaseService` subclasses has a model class, so no refusal that went could refuse one. The staged `PsGraphService.get_prerequisite_chain` answers its chain, where it answered a database error for any chain with a step in it | 84 source files, 58 test files, 12 docs; about 1,390 lines out, 640 in | #1843 |": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "ConversionOperations": Allow(_dto_ledger),
            "DTOProtocol": Allow(_dto_ledger),
            "DomainModelClassProtocol": Allow(_dto_ledger),
            "KnowledgeUnitDTO": Allow(_dto_ledger),
            "_ensure_configured_for_search": Allow(_dto_ledger),
            "_ensure_conversion_classes": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "| 6b | **Delete the tier.** The 28 entity DTO modules, `from_dto` / `to_dto` on every model, the protocols' DTO members, the entity half of `dto_helpers.py`, `GroupDTO`, the orphaned `UserProgress` and `Transcription` pairs, and the tier's tests, each rule they hold moved to its holder first ([§ What 6b deletes, and where each rule goes](#what-6b-deletes-and-where-each-rule-goes)) | 3,544 lines of DTO modules, plus the model methods, helpers and tests | none | wide, mechanical | #1845 |": {
            "GroupDTO": Allow(_dto_ledger),
            "dto_helpers": Allow(_dto_ledger),
        },
        "| 7 | **The non-entity DTOs.** Nine classes, each by [ruling 6](#ruling-6-the-non-entity-dtos) (the tenth, `GroupDTO`, goes in 6b), then `dto_helpers.py`, the Askesis converters, `enum_fields_for` and the DTO halves of three tests ([§ Stage 7's census](#stage-7s-census)) | 9 classes, 7 modules (1,193 lines) | none for a door or a page: no door reaches the two Askesis creates, whose stored node now carries the model's `updated_at` | 25 source files, 13 test files; 2,228 lines out, 322 in | #1847 |": {
            "GroupDTO": Allow(_dto_ledger),
            "dto_helpers": Allow(_dto_ledger),
            "enum_fields_for": Allow(_dto_ledger),
        },
        "| 8a | **The census and the simple row reads.** Stage 8's census of every backend read that hands `core/` a node's property map ([§ Stage 8's census](#stage-8s-census)). The reads that are simple projections move: `search_by_alias`, `query_foundational_knowledge` and the staged `search_entry_content` build the model in the adapter; `query_relationships_by_type`, `discover_semantic_bridges`, the staged `infer_transitive_relationships`, `list_for_pathstep` and the two designation reads answer a typed row; `find_cross_domain_connections` loses the property map no reader read | 10 backend methods; `LifePathCoreService._parse_datetime_field` | yes, same kind (D8): the foundational read ranks PathSteps only, where a Ku could take a place in its limit; a bridge or an inference whose links hold no confidence is read where the service raised `TypeError`; a designation stamp that is not a moment fails the read. Nothing a page shows changes for a value the writers store | 21 source files, 6 test files; about 900 lines in, 270 out | #1848 |": {
            "parse_datetime_field": Allow(_dto_ledger)
        },
        "| 8b | **The other remaining reads.** What [§ Stage 8's census](#stage-8s-census) leaves, but the post-write read, the search hub and the forms reads: the four insight reads and the two ingestion history reads build their models in the adapter; the staged `find_prerequisite_chain`, which both censuses missed, answers each end as its model; `traverse(include_properties=True)` and the two reads with no caller are deleted ([§ Stage 8b's census](#stage-8bs-census)) | 7 backend reads moved, 3 deleted | yes, same kind (D8): an ingestion history stamp is a `datetime`. Nothing a door stores or a page shows changes | 18 source files, 6 docs, 9 test files; about 670 lines in, 460 out | #1849 |": {
            "include_properties": Allow(_dto_ledger)
        },
        "| 8c | **The vault door's post-write read.** `read_entity_fields` handed `core/` a property map per uid, which the lenient readers in `status_transitions.py` read. `read_post_write_rows` answers a typed row per entity, of only the fields its completion or reopen event reads, each read by the mapper's rule for that field. Built from a written table of every case `main`'s read answers, measured through the door ([§ Stage 8c's census](#stage-8cs-census)) | 1 read; 5 lenient readers and 2 field maps | yes, by ruling: a node holding a value the read refuses in a field its event reads, or no `user_uid`, loses that one event (logged at ERROR) where `main` published it from a guess; the batch's other events are published. Only another writer stores such a value. A goal status spelled as only the mapper reads it reopens. Nothing the door stores changes, and no event changes for a value the door stores (measured: the 34 answers that differ are each a shape only another writer stores) | 6 source files, 5 test files, 3 docs | #1850 |": {
            "read_entity_fields": Allow(_dto_ledger)
        },
        "After 6a no code outside `core/models` names an entity DTO, `dto_class`, `DTOProtocol` or the": {
            "DTOProtocol": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "- on `Entity` (`core/models/entity.py`): `from_dto`, `_from_dto`, `to_dto`, and `_ABSENT`,": {
            "_from_dto": Allow(_dto_ledger)
        },
        "the sentinel `_from_dto` reads with;": {"_from_dto": Allow(_dto_ledger)},
        "members; the whole of `conversion_protocols.py` (`DTOConvertible` and `DomainModelConvertible`,": {
            "DTOConvertible": Allow(_dto_ledger),
            "DomainModelConvertible": Allow(_dto_ledger),
            "conversion_protocols": Allow(_dto_ledger),
        },
        "`EntityDTO.__init_subclass__` applies.": {"EntityDTO": Allow(_dto_ledger)},
        "- **The entity half of `core/models/dto_helpers.py`:** each function, and each": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "`dto_from_dict` / `dto_to_dict` parameter, that only the entity DTOs reach. Census them against": {
            "dto_from_dict": Allow(_dto_ledger),
            "dto_to_dict": Allow(_dto_ledger),
        },
        "- `habit/completion_dto.py` and `principle/reflection_dto.py`: `dto_from_dict`, `dto_to_dict`;": {
            "dto_from_dict": Allow(_dto_ledger),
            "dto_to_dict": Allow(_dto_ledger),
        },
        "- `user/user_dto.py`: `dto_to_dict`, `ensure_dict_fields`, `parse_datetime_fields`;": {
            "dto_to_dict": Allow(_dto_ledger),
            "ensure_dict_fields": Allow(_dto_ledger),
            "parse_datetime_fields": Allow(_dto_ledger),
        },
        "- `lifepath/lifepath_core_service.py`: `parse_datetime_field`;": {
            "parse_datetime_field": Allow(_dto_ledger)
        },
        "- `askesis.py`, `completion.py`, `reflection.py`: `domain_to_dto`;": {
            "domain_to_dto": Allow(_dto_ledger)
        },
        "`parse_enum_field`.": {"parse_enum_field": Allow(_dto_ledger)},
        "- **Two offset helpers:** `offset_to_jsonable` and `jsonable_to_offset`": {
            "jsonable_to_offset": Allow(_dto_ledger)
        },
        "reads a stored offset with `jsonable_to_offset`; read it through the mapper.": {
            "jsonable_to_offset": Allow(_dto_ledger)
        },
        "- **GroupDTO:** `GroupDTO`, `Group.from_dto` / `to_dto`, and the converter functions": {
            "GroupDTO": Allow(_dto_ledger)
        },
        "`group_pure_to_dto` and `group_dto_to_pure`. By [ruling 6](#ruling-6-the-non-entity-dtos) it": {
            "group_dto_to_pure": Allow(_dto_ledger),
            "group_pure_to_dto": Allow(_dto_ledger),
        },
        "goes with `dto_class`, which 6a removed.": {"dto_class": Allow(_dto_ledger)},
        "`JournalSubmissionDTO` and `JournalReportDTO` point at `UserEntryDTO`, and the `ku` import entry": {
            "JournalReportDTO": Allow(_dto_ledger),
            "JournalSubmissionDTO": Allow(_dto_ledger),
            "UserEntryDTO": Allow(_dto_ledger),
        },
        "points at `KuDTO`. Adding the deleted DTO names to DELETED is stage 9's work": {
            "KuDTO": Allow(_dto_ledger)
        },
        "| A user-owned entity has an owner (`_from_dto` refused a DTO with no `user_uid`) | the mapper: `UserOwnedEntity.user_uid` is required, and each of the 13 user-owned types refuses an absent or null `user_uid` with `UnreadableStoredValueError` | `test_mapper_refuses_unreadable_values.py` holds required fields in general, and one owner case: a Task with no `user_uid` (`no-owner`). **Add** one mapper test over the 13 types, absent and null |": {
            "_from_dto": Allow(_dto_ledger)
        },
        '| Stored list text reads as its items: a JSON list as its items, a lone JSON object as one item, `""` and null as none. Text that is not JSON is refused | the mapper (`_sequence_items`) | held only through `ensure_list_field` (two tests in `test_declared_types.py`). **Add** the lone-object, `""` and not-JSON cases as mapper reads |': {
            "ensure_list_field": Allow(_dto_ledger)
        },
        "| A list becomes a tuple | nobody: only `_from_dto` did it | none. A model built directly takes the value it is given, and 6a's fixtures pass tuples |": {
            "_from_dto": Allow(_dto_ledger)
        },
        "| The embedding fields are left out of a DTO | nobody: the model declares them and the mapper reads them | `test_dto_from_dict_embedding_filter.py` dies |": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "DTO class or `dto_class`. Five more test the tier without naming one:": {
            "dto_class": Allow(_dto_ledger)
        },
        "`update_from`);": {"update_from": Allow(_dto_ledger)},
        "- `test_dto_from_dict_embedding_filter.py`.": {"dto_from_dict": Allow(_dto_ledger)},
        "`_DateOnlyDTO`, `TestDtoToDictDateNormalization`) test `convert_dates_to_iso` and": {
            "convert_dates_to_iso": Allow(_dto_ledger)
        },
        "`dto_to_dict`, and go or stay with those helpers (above).": {
            "dto_to_dict": Allow(_dto_ledger)
        },
        "the `parse_time_field` cases. Until stage 7 it keeps the `parse_date_field`,": {
            "parse_date_field": Allow(_dto_ledger),
            "parse_time_field": Allow(_dto_ledger),
        },
        "`parse_datetime_field` and `ensure_dict_field` cases, and the census over the DTOs that remain.": {
            "ensure_dict_field": Allow(_dto_ledger),
            "parse_datetime_field": Allow(_dto_ledger),
        },
        "- `test_entity_type_status_coverage.py`: its `ActivityReportDTO` case;": {
            "ActivityReportDTO": Allow(_dto_ledger)
        },
        "- `test_resource_ku.py` (it dispatches through `Entity.from_dto`);": {
            "Entity.from_dto": Allow(_dto_ledger)
        },
        "- `test_habits_completion_service.py`: `HabitCompletionDTO`, stage 7;": {
            "HabitCompletionDTO": Allow(_dto_ledger)
        },
        "- **The six orchestration routes answer models.** The routes that answer `TaskDTO`": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "`/goals/critical-tasks`) and the two that answer `EventDTO` (`schedule_events`,": {
            "EventDTO": Allow(_dto_ledger)
        },
        "| `UserDTO`, `UserPreferencesDTO` | reading and writing an account | `User` through the mapper; `User` has no `to_dto` / `from_dto` at all | no caller to build; delete |": {
            "UserDTO": Allow(_dto_ledger),
            "UserPreferencesDTO": Allow(_dto_ledger),
        },
        "| `PrincipleReflectionDTO` | a reflection on a principle | live: `PrinciplesService` and `principles_api.py` over `UniversalNeo4jBackend[PrincipleReflection]` | no caller to build; delete |": {
            "PrincipleReflectionDTO": Allow(_dto_ledger)
        },
        "| `AskesisCreateDTO`, `AskesisUpdateDTO` | creating and changing a user's Askesis settings | staged: `create_askesis` / `update_askesis` are in `PLANNED_METHODS` and do call these, through helper functions | the capability stays staged; its methods build `Askesis` and the patch from the request |": {
            "AskesisCreateDTO": Allow(_dto_ledger),
            "AskesisUpdateDTO": Allow(_dto_ledger),
        },
        "| `AskesisDTO` | the default Askesis record | `get_or_create_for_user`, which has no caller in production (measured in stage 7: only its own file's `get_user_askesis` and a protocol name it, and nothing calls `get_user_askesis`) | build `Askesis` |": {
            "AskesisDTO": Allow(_dto_ledger)
        },
        "| `HabitCompletionDTO` | recording a completion | live; built and converted on the next line, twice | build `HabitCompletion` |": {
            "HabitCompletionDTO": Allow(_dto_ledger)
        },
        "| `GroupDTO` | none of its own; it was `GroupService`'s `dto_class` (it lives beside `Group` in `core/models/group/group.py`) | `Group` | goes with `dto_class`: 6a removed it as the `dto_class`, and 6b deletes it with `Group.from_dto` / `to_dto` and the converters `group_pure_to_dto` and `group_dto_to_pure` |": {
            "GroupDTO": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger, hits=3),
            "group_dto_to_pure": Allow(_dto_ledger),
            "group_pure_to_dto": Allow(_dto_ledger),
        },
        "| `AnalyticsSummaryDTO` | a generated analytics report | live: built in `analytics_service.py:394` and converted on the next statement by `dto_to_summary` | build `AnalyticsSummary` |": {
            "AnalyticsSummaryDTO": Allow(_dto_ledger),
            "dto_to_summary": Allow(_dto_ledger),
        },
        "| `SearchResultDTO` | a cross-domain search result | `SearchResponse` (`core/models/search_request.py`); the DTO is one re-export with no reader | no caller to build; delete |": {
            "SearchResultDTO": Allow(_dto_ledger)
        },
        "| Converter implementations | 1 | **3**: `dto_converters.py`, plus own copies in `base_analytics_service.py:173` and `relationships/unified_relationship_service.py:203` that build `dto_class(**data)` with no parsing. Live, both received only models (43 and 32 calls) |": {
            "dto_class": Allow(_dto_ledger),
            "dto_converters": Allow(_dto_ledger),
        },
        "| Routes answering a DTO | 4 (`TaskDTO`) | **6**: also `schedule_events` and `event_templates` answer `EventDTO` |": {
            "EventDTO": Allow(_dto_ledger),
            "TaskDTO": Allow(_dto_ledger),
        },
        "| `dto_class` plumbing | `DomainConfig` and its readers | also `core/models/relationship_registry.py` (a `dto_class` per domain) and `core/models/protocols/conversion_protocols.py` |": {
            "conversion_protocols": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger, hits=2),
        },
        "Until stage 1, services then called `self._to_domain_model(x, TaskDTO, Task)`, whose first branch": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "was `if isinstance(data, model_class): return data` (`core/utils/dto_converters.py`, deleted in": {
            "dto_converters": Allow(_dto_ledger)
        },
        "| `_hierarchy_mixin.py` | `get_children_raw`, `get_parent_raw`, `get_hierarchy_raw` | `mixins/hierarchy_read_mixin.py` |": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "same name, `get_hierarchy_raw`, that is not one of the twelve (A5). Stage 2 moved the twelve:": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "`entities_rich` item into a model through `to_domain_model(dict, dto_class, model_class)`. Since": {
            "dto_class": Allow(_dto_ledger)
        },
        "- `core/services/goal_task_generator.py`: nine `TaskDTO.create_task(...)`; it then does": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "`Task.from_dto(dto)` + `replace(...)` and creates through the Tasks door, and returns `TaskDTO`s": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "- `core/services/habit_event_scheduler.py`: seven `EventDTO(...)`.": {
            "EventDTO": Allow(_dto_ledger)
        },
        "- `EventDTO.create_event(...)`: `events/_orchestration_mixin.py:325`,": {
            "EventDTO": Allow(_dto_ledger)
        },
        "- 32 `*_dto.py` files, 4,222 lines. 25 are entity DTOs (one per `EntityType`) plus `EntityDTO`,": {
            "EntityDTO": Allow(_dto_ledger)
        },
        "`UserOwnedDTO`, `CurriculumDTO`.": {
            "CurriculumDTO": Allow(_dto_ledger),
            "UserOwnedDTO": Allow(_dto_ledger),
        },
        "- `core/models/dto_helpers.py` (616 lines): `dto_from_dict`, `dto_to_dict`, `domain_to_dto` and": {
            "domain_to_dto": Allow(_dto_ledger),
            "dto_from_dict": Allow(_dto_ledger),
            "dto_helpers": Allow(_dto_ledger),
            "dto_to_dict": Allow(_dto_ledger),
        },
        "their parsers. Outside `core/models`, `dto_from_dict` has one user and the other two none.": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "- `core/utils/dto_converters.py` is deleted (stage 4, with its last caller; its list twin went in": {
            "dto_converters": Allow(_dto_ledger)
        },
        "stage 3 with the mixin's `_to_domain_models` and its `ConversionOperations` declaration, the": {
            "ConversionOperations": Allow(_dto_ledger)
        },
        "singular in stage 2). `ConversionHelpersMixin` and `ConversionOperations` held only": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "ConversionOperations": Allow(_dto_ledger),
        },
        "- `dto_class` (6a removed every one): the `DomainConfig` field, set by the six activity domain": {
            "dto_class": Allow(_dto_ledger)
        },
        "`core/models/protocols/conversion_protocols.py`. None of the three reads `dto_class`: the first": {
            "conversion_protocols": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "`ConversionOperations` took, the third shows `dto_class` in a docstring example.": {
            "ConversionOperations": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "- `Entity.from_dto` / `_from_dto` / `to_dto` and each leaf's pair; `DTOProtocol` and the": {
            "DTOProtocol": Allow(_dto_ledger),
            "Entity.from_dto": Allow(_dto_ledger),
            "_from_dto": Allow(_dto_ledger),
        },
        "`.dto_class`; `UnifiedRelationshipService._dto_class` and its `dto_class` property;": {
            "dto_class": Allow(_dto_ledger, hits=3)
        },
        "`SemanticRelationshipLinker.dto_class`. `UnifiedRelationshipService._model_class` stays: the": {
            "dto_class": Allow(_dto_ledger)
        },
        "`SearchOperationsMixin._ensure_configured_for_search()` (nine calls) and": {
            "_ensure_configured_for_search": Allow(_dto_ledger)
        },
        "`HierarchyReadMixin._ensure_conversion_classes()` refused a service with no `dto_class` or": {
            "_ensure_conversion_classes": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "no longer unpacked; `TimeQueryMixin`'s four refusals (three on `self._dto_class is None`, one": {
            "dto_class": Allow(_dto_ledger)
        },
        "`dto_class` and `model_class` parameters, read by nothing.": {
            "dto_class": Allow(_dto_ledger)
        },
        "- `DomainModelClassProtocol` (`core/models/protocols/domain_model_protocol.py`): exported, used": {
            "DomainModelClassProtocol": Allow(_dto_ledger)
        },
        "by nothing; deleted in 6a with `DTOProtocol`.": {"DTOProtocol": Allow(_dto_ledger)},
        "`tests/unit/test_dto_from_dict_embedding_filter.py`,": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "(`grep -rl 'to_domain_model\\|dto_from_dict' tests`). The heaviest": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "`DTOProtocol`, the conversion round-trip tests.": {"DTOProtocol": Allow(_dto_ledger)},
        "- **Added by stage 6a.** These docs and skills name what 6a removed: `dto_class`, `_dto_class`,": {
            "dto_class": Allow(_dto_ledger, hits=2)
        },
        "`ConversionHelpersMixin`, `ConversionOperations` and `DTOProtocol`. Each sample that passes": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "ConversionOperations": Allow(_dto_ledger),
            "DTOProtocol": Allow(_dto_ledger),
        },
        "`dto_class=` now raises `TypeError`.": {"dto_class": Allow(_dto_ledger)},
        "five), and the DomainConfig line that lists `dto_class` first.": {
            "dto_class": Allow(_dto_ledger)
        },
        'runs as written". Its samples pass `dto_class=`. Its field table marks `dto_class` required.': {
            "dto_class": Allow(_dto_ledger, hits=2)
        },
        "`ConversionHelpersMixin` line, two `dto_class=` samples, and the `ConversionOperations`": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "ConversionOperations": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "- `docs/architecture/SERVICE_TOPOLOGY.md`: the mixin tree, which names `ConversionHelpersMixin`": {
            "ConversionHelpersMixin": Allow(_dto_ledger)
        },
        "as the row readers' foundation, and two `dto_class: TaskDTO` samples.": {
            "TaskDTO": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "- `docs/patterns/protocol_architecture.md`: the `ConversionHelpersMixin` →": {
            "ConversionHelpersMixin": Allow(_dto_ledger)
        },
        "`ConversionOperations` sample.": {"ConversionOperations": Allow(_dto_ledger)},
        "- `docs/patterns/LEARNING_ALIGNMENT_BRIDGE.md`: it says the bridge derives `dto_class` from the": {
            "dto_class": Allow(_dto_ledger)
        },
        "- Samples with `dto_class=` or `_dto_class` in eight more docs:": {
            "dto_class": Allow(_dto_ledger, hits=2)
        },
        "`_dto_class: type[DTOProtocol]`), `docs/investigations/PROTOCOL_MIXIN_ALIGNMENT_SOLUTIONS.md`,": {
            "DTOProtocol": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "- 59 tracked Markdown files name a deleted entity DTO, `_from_dto`, `read_as`,": {
            "_from_dto": Allow(_dto_ledger)
        },
        "`record_fields`, `conversion_protocols` or a deleted helper: 12 under `docs/decisions/`, 8": {
            "conversion_protocols": Allow(_dto_ledger)
        },
        "`Entity._from_dto` as the readers, and its line naming `test_dto_status_default.py` points at": {
            "_from_dto": Allow(_dto_ledger)
        },
        "`test_dto_from_dict_embedding_filter.py`.": {"dto_from_dict": Allow(_dto_ledger)},
        "`test_activity_create_validation_reach.py` (`GoalDTO`, `HabitDTO`),": {
            "GoalDTO": Allow(_dto_ledger),
            "HabitDTO": Allow(_dto_ledger),
        },
        "`test_choice_create_path_parity.py` (`ChoiceDTO.create_choice`), `test_task_create_edges.py`": {
            "ChoiceDTO": Allow(_dto_ledger)
        },
        "and `tests/integration/test_task_create_edge_roundtrip.py` (`TaskDTO`). Each states the": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "- The names for `stale_names` DELETED: the 28 entity DTO classes, `KnowledgeUnitDTO`,": {
            "KnowledgeUnitDTO": Allow(_dto_ledger)
        },
        "`GroupDTO`, `group_pure_to_dto`, `group_dto_to_pure`, `conversion_protocols`,": {
            "GroupDTO": Allow(_dto_ledger),
            "conversion_protocols": Allow(_dto_ledger),
            "group_dto_to_pure": Allow(_dto_ledger),
            "group_pure_to_dto": Allow(_dto_ledger),
        },
        "`DTOConvertible`, `DomainModelConvertible`, `read_as`, `record_fields`,": {
            "DTOConvertible": Allow(_dto_ledger),
            "DomainModelConvertible": Allow(_dto_ledger),
        },
        "`offset_to_jsonable`, `jsonable_to_offset`, `parse_time_field(s)`, `ensure_list_field(s)`,": {
            "ensure_list_field": Allow(_dto_ledger),
            "jsonable_to_offset": Allow(_dto_ledger),
            "parse_time_field": Allow(_dto_ledger),
        },
        "`read_json_text`, `convert_dates_to_iso`, `convert_datetimes_to_iso`,": {
            "convert_dates_to_iso": Allow(_dto_ledger),
            "convert_datetimes_to_iso": Allow(_dto_ledger),
            "read_json_text": Allow(_dto_ledger),
        },
        "`from_interaction_dto`.": {"from_interaction_dto": Allow(_dto_ledger)},
        "`docs/architecture/ANALYTICS_ARCHITECTURE.md` (§ `AnalyticsSummaryDTO`),": {
            "AnalyticsSummaryDTO": Allow(_dto_ledger)
        },
        "`docs/architecture/MODEL_ARCHITECTURE.md` (the `dto_from_dict` / `enum_fields_for` line, the": {
            "dto_from_dict": Allow(_dto_ledger),
            "enum_fields_for": Allow(_dto_ledger),
        },
        "`user/` and `askesis/` rows, the `dto_helpers.py` row), `docs/patterns/UNIFIED_INGESTION_GUIDE.md`": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "(`parse_enum_field`), `docs/patterns/DOMAIN_PATTERNS_CATALOG.md` (`domain_to_dto`),": {
            "domain_to_dto": Allow(_dto_ledger),
            "parse_enum_field": Allow(_dto_ledger),
        },
        "(`UserDTO`), `docs/roadmap/done/utc-instants-arc.md` (`dto_helpers`, three lines),": {
            "UserDTO": Allow(_dto_ledger),
            "dto_helpers": Allow(_dto_ledger),
        },
        "`docs/roadmap/done/submission-sharing-arc.md` (`dto_helpers.py:110-129`, history) and": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "neither `core/models/task/task_dto.py` nor `core/models/dto_helpers.py`; both are deleted, so": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "- The names for `stale_names` DELETED: `UserDTO`, `UserPreferencesDTO`,": {
            "UserDTO": Allow(_dto_ledger),
            "UserPreferencesDTO": Allow(_dto_ledger),
        },
        "`PrincipleReflectionDTO`, `AskesisDTO`, `AskesisCreateDTO`, `AskesisUpdateDTO`,": {
            "AskesisCreateDTO": Allow(_dto_ledger),
            "AskesisDTO": Allow(_dto_ledger),
            "AskesisUpdateDTO": Allow(_dto_ledger),
            "PrincipleReflectionDTO": Allow(_dto_ledger),
        },
        "`HabitCompletionDTO`, `AnalyticsSummaryDTO`, `SearchResultDTO`, `dto_helpers`,": {
            "AnalyticsSummaryDTO": Allow(_dto_ledger),
            "HabitCompletionDTO": Allow(_dto_ledger),
            "SearchResultDTO": Allow(_dto_ledger),
            "dto_helpers": Allow(_dto_ledger),
        },
        "`askesis_converters`, `search_models`, `domain_to_dto`, `dto_from_dict`, `dto_to_dict`,": {
            "askesis_converters": Allow(_dto_ledger),
            "domain_to_dto": Allow(_dto_ledger),
            "dto_from_dict": Allow(_dto_ledger),
            "dto_to_dict": Allow(_dto_ledger),
            "search_models": Allow(_dto_ledger),
        },
        "`parse_enum_field`, `parse_date_field(s)`, `parse_datetime_fields`, `ensure_dict_field(s)`,": {
            "ensure_dict_field": Allow(_dto_ledger),
            "parse_date_field": Allow(_dto_ledger),
            "parse_datetime_fields": Allow(_dto_ledger),
            "parse_enum_field": Allow(_dto_ledger),
        },
        "`convert_enums_to_values`, `enum_fields_for`, `dto_to_summary`, `summary_to_dto`,": {
            "convert_enums_to_values": Allow(_dto_ledger),
            "dto_to_summary": Allow(_dto_ledger),
            "enum_fields_for": Allow(_dto_ledger),
            "summary_to_dto": Allow(_dto_ledger),
        },
        "`askesis_create_request_to_dto`, `askesis_update_request_to_dto`,": {
            "askesis_create_request_to_dto": Allow(_dto_ledger),
            "askesis_update_request_to_dto": Allow(_dto_ledger),
        },
        "`create_askesis_dto_from_create_dto`, `askesis_update_changes`, `parse_datetime_field` (the": {
            "askesis_update_changes": Allow(_dto_ledger),
            "create_askesis_dto_from_create_dto": Allow(_dto_ledger),
            "parse_datetime_field": Allow(_dto_ledger),
        },
        "`include_properties` (history).": {"include_properties": Allow(_dto_ledger)},
        "- The names for `stale_names` DELETED: `get_batch_cross_domain_context`, `HierarchyContextRaw`,": {
            "HierarchyContextRaw": Allow(_dto_ledger),
            "get_batch_cross_domain_context": Allow(_dto_ledger),
        },
        "`_insight_from_node`, `get_hierarchy_raw` (stage 2 renamed the hierarchy mixin's read of that": {
            "_insight_from_node": Allow(_dto_ledger),
            "get_hierarchy_raw": Allow(_dto_ledger),
        },
        "- The names for `stale_names` DELETED: `read_entity_fields`, `EVENT_SOURCE_FIELDS`,": {
            "EVENT_SOURCE_FIELDS": Allow(_dto_ledger),
            "read_entity_fields": Allow(_dto_ledger),
        },
        "`REOPEN_EVENT_SOURCE_FIELDS`, and `status_transitions`' `_to_native`, `_as_date`,": {
            "EVENT_SOURCE_FIELDS": Allow(_dto_ledger),
            "REOPEN_EVENT_SOURCE_FIELDS": Allow(_dto_ledger),
            "_as_date": Allow(_dto_ledger),
            "_to_native": Allow(_dto_ledger),
        },
        "`_as_datetime`, `_as_int`, `_is_working_status` and `_stamp_of`.": {
            "_as_datetime": Allow(_dto_ledger),
            "_is_working_status": Allow(_dto_ledger),
            "_stamp_of": Allow(_dto_ledger),
        },
        "- `docs/roadmap/done/utc-instants-arc.md` names `status_transitions._as_datetime` four times and": {
            "_as_datetime": Allow(_dto_ledger)
        },
        "`_as_date` once, each in its record of what the arc found or a PR did; its PR 5 record points": {
            "_as_date": Allow(_dto_ledger)
        },
        "- The names for `stale_names` DELETED: `_rows_with_submitter`, and": {
            "_rows_with_submitter": Allow(_dto_ledger)
        },
        "`get_submissions_for_template_for_teacher` (a method two docstrings and": {
            "get_submissions_for_template_for_teacher": Allow(_dto_ledger)
        },
        "- The names for `stale_names` DELETED: `get_dict_score`, `entity_type_value` and": {
            "get_dict_score": Allow(_dto_ledger)
        },
        "`get_entity_type_value` (their one runtime caller stamped the `_domain` key 8e deletes), and": {
            "get_entity_type_value": Allow(_dto_ledger)
        },
        "the search rows' keys `_domain`, `_score`, `_match_reason`, `_graph_context` and `_row_facts`.": {
            "_match_reason": Allow(_dto_ledger)
        },
        "mixin's protocol pin (`conversion_helpers_mixin.py:135`). `semantic_relationship_linker.py`": {
            "conversion_helpers_mixin": Allow(_dto_ledger)
        },
        "(`Task.from_dto(TaskDTO(priority=Priority.HIGH.value, ...))`), a model no read builds; the dict": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "- **The grep for test callers** (`to_domain_model\\|dto_from_dict`) also matches three files that": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "call `dto_from_dict` and no converter (`test_search_visibility_scoping.py`,": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "`test_ku_three_tier.py`, `test_dto_from_dict_embedding_filter.py`).": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "- **One name, two reads.** The table above gave `get_hierarchy_raw` two definitions. The one in": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "(`ancestor` with its `depth`, `child`, `sibling`), which its `HierarchyContextRaw` annotation": {
            "HierarchyContextRaw": Allow(_dto_ledger)
        },
        "`HierarchyContextRaw` is now used by it alone. The shared reads answer a new TypedDict,": {
            "HierarchyContextRaw": Allow(_dto_ledger)
        },
        "`HierarchyContext[T]`, rather than a reused `HierarchyContextRaw`, because the organizes read's": {
            "HierarchyContextRaw": Allow(_dto_ledger)
        },
        "read, stage 4). `ConversionHelpersMixin._to_domain_models`, its `ConversionOperations`": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "ConversionOperations": Allow(_dto_ledger),
        },
        "declaration and `to_domain_models` are deleted; `ConversionOperations` takes no type parameter.": {
            "ConversionOperations": Allow(_dto_ledger)
        },
        "- on the two sharing reads, an exception for a bad value in a field `EntityDTO` parses, and the": {
            "EntityDTO": Allow(_dto_ledger)
        },
        "reads, `EntityDTO` read `tags` as a list and `metadata` as a dict; the model holds a tuple and a": {
            "EntityDTO": Allow(_dto_ledger)
        },
        "`PathStepDTO`). After: none in `core/`, `adapters/`, `ui/` or `services_bootstrap/`; the one": {
            "PathStepDTO": Allow(_dto_ledger)
        },
        "left in a first-party tree is the demo's `TaskDTO.from_dict` (stage 6).": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "`core/utils/dto_converters.py` is deleted, with `get_model_from_rich_context`, the step-building": {
            "dto_converters": Allow(_dto_ledger)
        },
        "files changed, `dto_converters.py` deleted among them. Four readers parsed a stored string by hand and are typed reads now:": {
            "dto_converters": Allow(_dto_ledger)
        },
        "- **Sites.** Before: 19 DTO constructions (nine `TaskDTO.create_task` in `goal_task_generator.py`,": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "seven `EventDTO(...)` in `habit_event_scheduler.py`, three `EventDTO.create_event` in": {
            "EventDTO": Allow(_dto_ledger, hits=2)
        },
        "found no other `TaskDTO` or `EventDTO` construction outside `core/models` but the demo's.": {
            "EventDTO": Allow(_dto_ledger),
            "TaskDTO": Allow(_dto_ledger),
        },
        "`core/models` and `tests/`, `TaskDTO` and `EventDTO` are named only as the two domain configs'": {
            "EventDTO": Allow(_dto_ledger),
            "TaskDTO": Allow(_dto_ledger),
        },
        "`dto_class`, in examples of a domain config (`DomainConfig`'s docstrings, the mixins README) and": {
            "dto_class": Allow(_dto_ledger)
        },
        "`Task | TaskDTO` for the generator, and takes `Task`. **Test files: 7**: the two create-door unit": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "section says where `TaskDTO` is named), and a rename in two integration tests.": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "- one of the 28 entity DTO classes, or the `KnowledgeUnitDTO` alias;": {
            "KnowledgeUnitDTO": Allow(_dto_ledger)
        },
        "- `dto_class` or `_dto_class`;": {"dto_class": Allow(_dto_ledger, hits=2)},
        "- `DTOProtocol`, `ConversionHelpersMixin` or `ConversionOperations`.": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "ConversionOperations": Allow(_dto_ledger),
            "DTOProtocol": Allow(_dto_ledger),
        },
        "`relationship_registry.py`'s 16 `dto_class` entries, and `DTOProtocol` in two files under": {
            "DTOProtocol": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "`protocols/`. The 33 test files left are on 6b's list, with five more the census cannot see. The census leaves out `dto_helpers.py`, where": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "`dto_class` is `domain_to_dto`'s own name for the class it builds, not the config field.": {
            "domain_to_dto": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger),
        },
        "`dto_class` or no `model_class`.": {"dto_class": Allow(_dto_ledger)},
        "- So no configured service could be refused by the 9 `_ensure_configured_for_search` calls, the": {
            "_ensure_configured_for_search": Allow(_dto_ledger)
        },
        "3 `_ensure_conversion_classes` calls or `TimeQueryMixin`'s 4 refusals.": {
            "_ensure_conversion_classes": Allow(_dto_ledger)
        },
        "pass a tuple wherever `_from_dto` turned a list into one.": {
            "_from_dto": Allow(_dto_ledger)
        },
        "- For a LearningPath or PathStep the model also stores `visibility`. Where a `CurriculumDTO`": {
            "CurriculumDTO": Allow(_dto_ledger)
        },
        "| Files passing a deleted `dto_from_dict` / `dto_to_dict` parameter | 30 | 0 |": {
            "dto_from_dict": Allow(_dto_ledger),
            "dto_to_dict": Allow(_dto_ledger),
        },
        "`test_offset_helpers.py`, `test_activity_template_vault_door.py` (`jsonable_to_offset`) and": {
            "jsonable_to_offset": Allow(_dto_ledger)
        },
        "`test_dto_date_write_normalization.py` (`convert_dates_to_iso`). The non-entity models' pairs,": {
            "convert_dates_to_iso": Allow(_dto_ledger)
        },
        "- `Interaction.from_interaction_dto` existed, had no caller, and was not listed. It went with": {
            "from_interaction_dto": Allow(_dto_ledger)
        },
        "`Entity._from_dto` and by tests. They went with it. `declared_types.py` keeps `field_types`": {
            "_from_dto": Allow(_dto_ledger)
        },
        "- `templates/offset_helpers.py`'s `offset_to_jsonable` / `jsonable_to_offset` were the": {
            "jsonable_to_offset": Allow(_dto_ledger)
        },
        "- `dto_helpers.py` keeps what the stage-7 DTOs, `domain_to_dto` and": {
            "domain_to_dto": Allow(_dto_ledger),
            "dto_helpers": Allow(_dto_ledger),
        },
        "`LifePathCoreService.parse_datetime_field` use. `dto_from_dict` keeps `enum_fields`,": {
            "dto_from_dict": Allow(_dto_ledger),
            "parse_datetime_field": Allow(_dto_ledger),
        },
        "`date_fields`, `datetime_fields` and `dict_fields`; `dto_to_dict` keeps `enum_fields`.": {
            "dto_to_dict": Allow(_dto_ledger)
        },
        "- `search_models.py` held only `SearchResultDTO`, so the module went whole, with its one-line": {
            "SearchResultDTO": Allow(_dto_ledger),
            "search_models": Allow(_dto_ledger),
        },
        "- `enum_fields_for` had one production reader, `PrincipleReflectionDTO.from_dict`. It went;": {
            "PrincipleReflectionDTO": Allow(_dto_ledger),
            "enum_fields_for": Allow(_dto_ledger),
        },
        "- `HabitCompletionDTO`: the two writers in `HabitsCompletionService` build `HabitCompletion`": {
            "HabitCompletionDTO": Allow(_dto_ledger)
        },
        "- `AnalyticsSummaryDTO`: `generate_report` builds `AnalyticsSummary`. `dto_to_summary`'s title": {
            "AnalyticsSummaryDTO": Allow(_dto_ledger),
            "dto_to_summary": Allow(_dto_ledger),
        },
        "- `AskesisDTO`, `AskesisCreateDTO`, `AskesisUpdateDTO` and `askesis_converters.py`:": {
            "AskesisCreateDTO": Allow(_dto_ledger),
            "AskesisDTO": Allow(_dto_ledger),
            "AskesisUpdateDTO": Allow(_dto_ledger),
            "askesis_converters": Allow(_dto_ledger),
        },
        "- `PrincipleReflectionDTO`, `UserDTO`, `UserPreferencesDTO`, `SearchResultDTO`: deleted; no": {
            "PrincipleReflectionDTO": Allow(_dto_ledger),
            "SearchResultDTO": Allow(_dto_ledger),
            "UserDTO": Allow(_dto_ledger),
            "UserPreferencesDTO": Allow(_dto_ledger),
        },
        "- `core/models/dto_helpers.py` is deleted. Its one reader outside the tier,": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "`LifePathCoreService`'s two designation reads, keeps `parse_datetime_field` as a private": {
            "parse_datetime_field": Allow(_dto_ledger)
        },
        "Its `parse_datetime_field` cases moved to the reader:": {
            "parse_datetime_field": Allow(_dto_ledger)
        },
        "16 on `main`) and its `CurriculumContent` run; the half that named `dto_helpers`' in-place": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "parsers, and the `UserDTO` and `HabitCompletionDTO` runs, went with them.": {
            "HabitCompletionDTO": Allow(_dto_ledger),
            "UserDTO": Allow(_dto_ledger),
        },
        "- `parse_enum_field`'s cases now hold `read_enum_value`, the mapper's rule: through": {
            "parse_enum_field": Allow(_dto_ledger)
        },
        "- `UserDTO.from_dict` refused a stored zone name zoneinfo does not list. No live read went": {
            "UserDTO": Allow(_dto_ledger)
        },
        "- `dto_to_dict`'s case in `test_declared_types.py` and `enum_fields_for`'s two cases went with": {
            "dto_to_dict": Allow(_dto_ledger),
            "enum_fields_for": Allow(_dto_ledger),
        },
        "`_parse_datetime_field` is deleted, and the two designation reads in the service propagate the": {
            "parse_datetime_field": Allow(_dto_ledger)
        },
        "It missed one that is: `_TraversalMixin.traverse(include_properties=True)`, whose": {
            "include_properties": Allow(_dto_ledger)
        },
        "- `read_entity_fields`: a projection of named fields keyed by uid, read by the lenient": {
            "read_entity_fields": Allow(_dto_ledger)
        },
        "`_as_int` / `_as_date` / `_as_datetime` in `status_transitions.py`; its row needs a rule and": {
            "_as_date": Allow(_dto_ledger),
            "_as_datetime": Allow(_dto_ledger),
        },
        "- `traverse(include_properties=True)` (above).": {
            "include_properties": Allow(_dto_ledger)
        },
        "- With no caller: `get_batch_cross_domain_context` (declared on the base port) and": {
            "get_batch_cross_domain_context": Allow(_dto_ledger)
        },
        "`_OrganizesMixin.get_hierarchy_raw` (no port).": {"get_hierarchy_raw": Allow(_dto_ledger)},
        "| `InsightBackend.get`, `get_active_insights`, `get_insights_for_entity`, `get_insight_history` | `PersistedInsight` (`get`: or None); `_insight_from_node` moves into the adapter, and an insight it cannot read fails the read as a `Result` | the insights pages and routes |": {
            "_insight_from_node": Allow(_dto_ledger)
        },
        "| `traverse(include_properties=True)` | the parameter and its `properties(node)` branch are deleted; a row is uid, labels and depth | none: the facade method has no production caller |": {
            "include_properties": Allow(_dto_ledger)
        },
        "| `_TraversalMixin.get_batch_cross_domain_context` | deleted, with its port declaration | none |": {
            "get_batch_cross_domain_context": Allow(_dto_ledger)
        },
        "| `_OrganizesMixin.get_hierarchy_raw` | deleted, with `HierarchyContextRaw` | none |": {
            "HierarchyContextRaw": Allow(_dto_ledger),
            "get_hierarchy_raw": Allow(_dto_ledger),
        },
        "retired only on evidence. `get_batch_cross_domain_context`'s one caller went in #208 (the": {
            "get_batch_cross_domain_context": Allow(_dto_ledger)
        },
        "the same links on live paths, and its Cypher used the retired `|:` syntax. `get_hierarchy_raw`": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "siblings). `include_properties=True` handed `core/` the property map of any node a pattern": {
            "include_properties": Allow(_dto_ledger)
        },
        "`read_entity_fields`, `EVENT_SOURCE_FIELDS`,": {
            "EVENT_SOURCE_FIELDS": Allow(_dto_ledger),
            "read_entity_fields": Allow(_dto_ledger),
        },
        "`REOPEN_EVENT_SOURCE_FIELDS` and the lenient readers (`_to_native`, `_as_date`, `_as_datetime`,": {
            "EVENT_SOURCE_FIELDS": Allow(_dto_ledger),
            "REOPEN_EVENT_SOURCE_FIELDS": Allow(_dto_ledger),
            "_as_date": Allow(_dto_ledger),
            "_as_datetime": Allow(_dto_ledger),
            "_to_native": Allow(_dto_ledger),
        },
        "`_as_int`, `_is_working_status`) are deleted.": {"_is_working_status": Allow(_dto_ledger)},
        "limit are `main`'s. `_rows_with_submitter` is deleted.": {
            "_rows_with_submitter": Allow(_dto_ledger)
        },
        "- **Deleted.** `get_dict_score`; `BaseService.entity_type_value`, its abstract twin on": {
            "get_dict_score": Allow(_dto_ledger)
        },
        "`SearchOperationsMixin`, `DomainConfig.get_entity_type_value` and the test that pinned them,": {
            "get_entity_type_value": Allow(_dto_ledger)
        },
        "`_score`, `_match_reason`, `_graph_context`, `_row_facts` and the neighbours' `<name>_count`,": {
            "_match_reason": Allow(_dto_ledger)
        },
        "- **Static:** from stage 1 until stage 4 deleted the last of them, the converter, the mixin's conversion methods (one since stage 2) and `ConversionOperations` took": {
            "ConversionOperations": Allow(_dto_ledger)
        },
        "`core/utils/dto_converters.py` change `data: object` to `data: dict[str, object] | DTOProtocol`": {
            "DTOProtocol": Allow(_dto_ledger),
            "dto_converters": Allow(_dto_ledger),
        },
        "classes, `KnowledgeUnitDTO`, `dto_class`, `_dto_class`, `DTOProtocol`, `ConversionHelpersMixin`,": {
            "ConversionHelpersMixin": Allow(_dto_ledger),
            "DTOProtocol": Allow(_dto_ledger),
            "KnowledgeUnitDTO": Allow(_dto_ledger),
            "dto_class": Allow(_dto_ledger, hits=2),
        },
        "`ConversionOperations`) by file, in three sections: production, `core/models/` (all but the": {
            "ConversionOperations": Allow(_dto_ledger)
        },
        "entity DTO names, and not `dto_helpers.py`), and tests. Run it on `main` and on the head. Comments": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "classes' names, `KnowledgeUnitDTO`, `GroupDTO`, `_from_dto`, `from_interaction_dto`,": {
            "GroupDTO": Allow(_dto_ledger),
            "KnowledgeUnitDTO": Allow(_dto_ledger),
            "_from_dto": Allow(_dto_ledger),
            "from_interaction_dto": Allow(_dto_ledger),
        },
        "`conversion_protocols`, `DTOConvertible`, `DomainModelConvertible`, `group_pure_to_dto`,": {
            "DTOConvertible": Allow(_dto_ledger),
            "DomainModelConvertible": Allow(_dto_ledger),
            "conversion_protocols": Allow(_dto_ledger),
            "group_pure_to_dto": Allow(_dto_ledger),
        },
        "`group_dto_to_pure` and the deleted helpers; a second section for a def or call of `from_dto` /": {
            "group_dto_to_pure": Allow(_dto_ledger)
        },
        "`to_dto` outside the non-entity models and invoices; a third for the deleted `dto_from_dict` /": {
            "dto_from_dict": Allow(_dto_ledger)
        },
        "`dto_to_dict` keywords. Exit 1 on any hit: non-empty on `main`, empty on the head.": {
            "dto_to_dict": Allow(_dto_ledger)
        },
        "`reflection_dto`, `askesis_dto`, `completion_dto`, `askesis_converters`, `search_models` and": {
            "askesis_converters": Allow(_dto_ledger),
            "search_models": Allow(_dto_ledger),
        },
        "`dto_helpers` (as an import's module part or alias), the helpers only they read (every": {
            "dto_helpers": Allow(_dto_ledger)
        },
        "`dto_helpers` function, the four Askesis converters and `_enum_value`, `dto_to_summary`,": {
            "dto_helpers": Allow(_dto_ledger),
            "dto_to_summary": Allow(_dto_ledger),
        },
        "`summary_to_dto`, `enum_fields_for`), and a def or call of `from_dto` / `to_dto` outside the": {
            "enum_fields_for": Allow(_dto_ledger),
            "summary_to_dto": Allow(_dto_ledger),
        },
        "`dto_from_dict`, `EntityDTO.__post_init__` and `Entity._from_dto`, and records branch, calling": {
            "EntityDTO": Allow(_dto_ledger),
            "_from_dto": Allow(_dto_ledger),
            "dto_from_dict": Allow(_dto_ledger),
        },
        "`dataclasses.fields(EntityDTO.registered_types()[t])` for each type.": {
            "EntityDTO": Allow(_dto_ledger)
        },
        "| `mixins/hierarchy_read_mixin.py:140` `get_entity_hierarchy` | `get_hierarchy_raw` | read | 2 |": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "| `mixins/hierarchy_read_mixin.py:144` `get_entity_hierarchy` | `get_hierarchy_raw` | read | 1 |": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "| `mixins/hierarchy_read_mixin.py:147` `get_entity_hierarchy` | `get_hierarchy_raw` | read | 1 |": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "| `user/user_context_service.py:555` `create_tasks_from_goal_context` | the task generator (a `TaskDTO`) | read | 14 |": {
            "TaskDTO": Allow(_dto_ledger)
        },
        "| `events/events_search_service.py:268` (`EventDTO`) | `get_events_on_date` |": {
            "EventDTO": Allow(_dto_ledger)
        },
        "| `report/activity_report_service.py:71` (`ActivityReportDTO`) | `find_by_period`, `get_for_user`, `get_history` (ActivityReport backend) |": {
            "ActivityReportDTO": Allow(_dto_ledger)
        },
        "| `sharing/unified_sharing_service.py:317`, `:374` (`EntityDTO`) | `query_shared_with_me`, `query_shared_by_me` (any type: `ENTITY_TYPE_CLASS_MAP` in the adapter; the shared-with-me list hands the page a DTO as its `entity`) |": {
            "EntityDTO": Allow(_dto_ledger)
        },
        "| `askesis/context_retriever.py:726` (`PathStepDTO`) | the PathStep-in-progress read (the rich context's step map; stage 4) |": {
            "PathStepDTO": Allow(_dto_ledger)
        },
        "| `askesis/context_retriever.py:899` (`ResourceDTO`) | `get_cited_resources` (PathStep backend; `ps_service.py:715` reads the same rows as dicts and moves with it) |": {
            "ResourceDTO": Allow(_dto_ledger)
        },
        "named fields, not a property map, and `traverse(include_properties=True)` was missing.": {
            "include_properties": Allow(_dto_ledger)
        },
        "`get_batch_cross_domain_context`, and three `_lp_intelligence_mixin` reads that collect nodes.": {
            "get_batch_cross_domain_context": Allow(_dto_ledger)
        },
        "`read_entity_fields` (`ingestion_write_backend.py`) returns a projection of named properties,": {
            "read_entity_fields": Allow(_dto_ledger)
        },
        "`get_hierarchy_raw` in `_organizes_mixin.py` (PathStep and UserEntry backends): ORGANIZES context": {
            "get_hierarchy_raw": Allow(_dto_ledger)
        },
        "over `:Entity` nodes of any type, with no caller and no port, annotated `HierarchyContextRaw`,": {
            "HierarchyContextRaw": Allow(_dto_ledger)
        },
        "`core/` builds it from the property map today (`_insight_from_node` in": {
            "_insight_from_node": Allow(_dto_ledger)
        },
    },
}


def _allowed_count(rel_path: str, line_text: str, identifier: str) -> int:
    """How many hits of ``identifier`` on lines reading ``line_text`` in ``rel_path`` are
    audited-intentional.

    0 when the occurrence is not allowlisted. The scanner suppresses only this many hits
    across the doc's lines with that text and reports the rest. ``rel_path`` is the
    forward-slash path relative to ROOT (matches the ALLOWED_OCCURRENCES keys and the
    display path used elsewhere); ``line_text`` is spelled as ``_line_texts`` spells it.
    """
    entry = ALLOWED_OCCURRENCES.get(rel_path, {}).get(line_text, {}).get(identifier)
    return entry.hits if entry else 0


def _allow_entry(line_text: str, hits: Counter[str]) -> str:
    """The whole ALLOWED_OCCURRENCES entry for ``line_text``: it replaces the text's present one.

    ``hits`` holds every identifier the doc's lines with that text name, each with its raw
    hit count — granted or reported alike, so an identifier already fully granted there
    keeps its grant. Sorted by identifier; ``Allow(...)`` is where the rationale goes.
    """
    grants = (
        f"{identifier!r}: " + ("Allow(...)" if count == 1 else f"Allow(..., hits={count})")
        for identifier, count in sorted(hits.items())
    )
    return f"{line_text!r}: {{{', '.join(grants)}}},"


def _line_texts(md_file: Path) -> list[str]:
    """Each line of ``md_file`` as an ALLOWED_OCCURRENCES key spells it: stripped.

    Read and split exactly as ``scan_file`` reads and splits, so index ``lineno - 1``
    is the line a hit at ``lineno`` sits on.
    """
    content = md_file.read_text(encoding="utf-8", errors="ignore")
    return [line.strip() for line in content.splitlines()]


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
    # Per-anchor suppression tally: an allowlisted (file, line text, identifier) absorbs
    # only its audited COUNT of hits; a surplus hit on a line with that text is reported.
    suppressed: Counter[tuple[str, str, str]] = Counter()

    for md_file in md_files:
        issues = scan_file(md_file)
        if not issues:
            continue
        rel = md_file.relative_to(ROOT)
        texts = _line_texts(md_file)
        # Every hit per line text, and the texts with a reported one: --verbose prints the
        # whole entry for each of those texts.
        hits_on: dict[str, Counter[str]] = {}
        reported_on: dict[str, None] = {}
        for lineno, old, new, kind in issues:
            anchor = (str(rel), texts[lineno - 1], old)
            hits_on.setdefault(anchor[1], Counter())[old] += 1
            if suppressed[anchor] < _allowed_count(*anchor):
                suppressed[anchor] += 1  # audited intentional mention — see ALLOWED_OCCURRENCES
                continue
            all_issues.append((rel, lineno, old, new, kind))
            reported_on[anchor[1]] = None
            if args.verbose:
                print(f"  [{kind}] {rel}:{lineno}  {old}")
        if args.verbose:
            for text in reported_on:
                print(f"      allow as: {_allow_entry(text, hits_on[text])}")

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
