# Cross-Reference Index: Skills ↔ Documentation

**Purpose:** Single source of truth for bidirectional skill-documentation mapping.

**Generated:** This file is auto-generated from `skills_metadata.yaml` and pattern doc frontmatter.
**Regenerate:** Run `uv run python scripts/generate_cross_reference_index.py`

---

## By Skill

For each skill, this section shows all related documentation (architecture docs, patterns, ADRs).

### @accessibility-guide

**Description:** Expert guide for building accessible web applications following WCAG standards

**Patterns (Primary):**
- [HTMX_ACCESSIBILITY_PATTERNS.md](patterns/HTMX_ACCESSIBILITY_PATTERNS.md)
- [UI_COMPONENT_PATTERNS.md](patterns/UI_COMPONENT_PATTERNS.md)

### @activity-domains

**Description:** Activity domain patterns (Tasks, Goals, Habits, Events, Choices, Principles)

**Architecture:**
- [ENTITY_TYPE_ARCHITECTURE.md](architecture/ENTITY_TYPE_ARCHITECTURE.md)

**Patterns (Primary):**
- [SERVICE_CONSOLIDATION_PATTERNS.md](patterns/SERVICE_CONSOLIDATION_PATTERNS.md)

**Domain Docs:**
- [tasks.md](domains/tasks.md)
- [goals.md](domains/goals.md)
- [habits.md](domains/habits.md)

**Patterns (Additional):**
- [OWNERSHIP_VERIFICATION.md](patterns/OWNERSHIP_VERIFICATION.md)
- [KNOWLEDGE_APPLICATION_TRACKING.md](patterns/KNOWLEDGE_APPLICATION_TRACKING.md)

**ADRs:**
- [ADR-086](decisions/ADR-086-universal-owns-and-attends-attendance.md)
- [ADR-087](decisions/ADR-087-status-guarded-conditional-writes.md)
- [ADR-090](decisions/ADR-090-one-link-per-fact-a-view-per-domain.md)
- [ADR-044](decisions/ADR-044-neo4j-committed-architectural-choice.md)
- [ADR-056](decisions/ADR-056-service-layer-label-split.md)
- [ADR-066](decisions/ADR-066-typed-update-intents.md)

### @base-ai-service

**Description:** BaseAIService for AI/LLM features (optional)

**Intelligence:**
- [INTELLIGENCE_SERVICES_INDEX.md](intelligence/INTELLIGENCE_SERVICES_INDEX.md)

**ADRs:**
- [ADR-024](decisions/ADR-024-base-intelligence-service-migration.md)
- [ADR-043](decisions/ADR-043-intelligence-tier-toggle.md)
- [ADR-063](decisions/ADR-063-llm-embeddings-sdk-ports.md)
- [ADR-074](decisions/ADR-074-post-persist-embedding-events.md)

### @base-analytics-service

**Description:** BaseAnalyticsService for domain analytics

**Intelligence:**
- [INTELLIGENCE_SERVICES_INDEX.md](intelligence/INTELLIGENCE_SERVICES_INDEX.md)

**Patterns (Primary):**
- [SERVICE_CONSOLIDATION_PATTERNS.md](patterns/SERVICE_CONSOLIDATION_PATTERNS.md)

**Patterns (Additional):**
- [CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md](patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md)
- [STANDALONE_SERVICE_PATTERN.md](patterns/STANDALONE_SERVICE_PATTERN.md)
- [UNIFIED_RELATIONSHIP_SERVICE.md](patterns/UNIFIED_RELATIONSHIP_SERVICE.md)
- [search_service_pattern.md](patterns/search_service_pattern.md)

**ADRs:**
- [ADR-024](decisions/ADR-024-base-intelligence-service-migration.md)
- [ADR-031](decisions/ADR-031-baseservice-mixin-decomposition.md)
- [ADR-030](decisions/ADR-030-dual-track-assessment-pattern.md)
- [ADR-080](decisions/ADR-080-auradb-three-horizon-strategy.md)

### @chartjs

**Description:** Chart.js data visualization in SKUEL

**Architecture:**
- [ALPINE_JS_ARCHITECTURE.md](architecture/ALPINE_JS_ARCHITECTURE.md)

**Patterns (Primary):**
- [INSIGHT_ACTION_TRACKING.md](patterns/INSIGHT_ACTION_TRACKING.md)

### @curriculum-domains

**Description:** Curriculum domain patterns (KU, PS, LP)

**Architecture:**
- [CURRICULUM_GROUPING_PATTERNS.md](architecture/CURRICULUM_GROUPING_PATTERNS.md)

**Domain Docs:**
- [ku.md](domains/ku.md)
- [ps.md](domains/ps.md)
- [lp.md](domains/lp.md)
- [moc.md](domains/moc.md)

**Patterns (Additional):**
- [OWNERSHIP_VERIFICATION.md](patterns/OWNERSHIP_VERIFICATION.md)

**ADRs:**
- [ADR-013](decisions/ADR-013-ku-uid-flat-identity.md)
- [ADR-023](decisions/ADR-023-curriculum-baseservice-migration.md)
- [ADR-091](decisions/ADR-091-one-door-for-curriculum.md)

### @docker

**Description:** SKUEL's Docker setup — two-directory compose split, the production droplet stack (app + Caddy → AuraDB), Dockerfile.production conventions, startup sequences, and ./dev deploy

**Other:**
- [DO_MIGRATION_GUIDE.md](deployment/DO_MIGRATION_GUIDE.md)

**ADRs:**
- [ADR-052](decisions/ADR-052-firefly-iii-finance-integration.md)

### @docs-skills-evolution

**Description:** How SKUEL's documentation and skills evolve in rhythm with the ecosystem

**Patterns (Primary):**
- [DOCSTRING_STANDARDS.md](patterns/DOCSTRING_STANDARDS.md)

**Other:**
- [ADR-TEMPLATE.md](decisions/ADR-TEMPLATE.md)

### @domain-route-config

**Description:** Configuration-driven route registration for *_routes.py files using DomainRouteConfig

**Patterns (Primary):**
- [DOMAIN_ROUTE_CONFIG_PATTERN.md](patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md)

**Other:**
- [DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md](migrations/DOMAIN_ROUTE_CONFIG_MIGRATION_2026-02-03.md)

**Patterns (Additional):**
- [ROUTE_FACTORIES.md](patterns/ROUTE_FACTORIES.md)
- [FASTHTML_ROUTE_REGISTRATION.md](patterns/FASTHTML_ROUTE_REGISTRATION.md)
- [ROUTE_DECORATOR_ARCHITECTURE.md](patterns/ROUTE_DECORATOR_ARCHITECTURE.md)

**ADRs:**
- [ADR-020](decisions/ADR-020-fasthtml-route-registration-pattern.md)
- [ADR-066](decisions/ADR-066-typed-update-intents.md)

### @fasthtml

**Description:** FastHTML - Python's server-rendered hypermedia framework

**Patterns (Primary):**
- [FASTHTML_ROUTE_REGISTRATION.md](patterns/FASTHTML_ROUTE_REGISTRATION.md)
- [FASTHTML_TYPE_HINTS_GUIDE.md](patterns/FASTHTML_TYPE_HINTS_GUIDE.md)
- [ROUTE_FACTORIES.md](patterns/ROUTE_FACTORIES.md)

**Patterns (Additional):**
- [DOMAIN_ROUTE_CONFIG_PATTERN.md](patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md)
- [ROUTE_FACTORIES.md](patterns/ROUTE_FACTORIES.md)
- [ROUTE_NAMING_CONVENTION.md](patterns/ROUTE_NAMING_CONVENTION.md)
- [ROUTE_DECORATOR_ARCHITECTURE.md](patterns/ROUTE_DECORATOR_ARCHITECTURE.md)

**ADRs:**
- [ADR-020](decisions/ADR-020-fasthtml-route-registration-pattern.md)
- [ADR-071](decisions/ADR-071-skuel-tailwind-component-layer.md)

### @journals

**Description:** Implementation guide for Journals (7th Activity Domain) — Periodic Notes (UserEntry), zero-persistence Audio/File Transcription (je_out/, ProcessingMode), and optional AI Reflection Workshop (STANDARD/FOUNDER tiers, DNWF stages, JournalService, instruction_loader)

**Architecture:**
- [JOURNALS_DOMAIN_ARCHITECTURE.md](architecture/JOURNALS_DOMAIN_ARCHITECTURE.md)

**ADRs:**
- [ADR-003](decisions/ADR-003-journals-service-query.md)
- [ADR-054](decisions/ADR-054-user-entry-unified-submissions.md)
- [ADR-070](decisions/ADR-070-bidirectional-vault-bridge.md)
- [ADR-073](decisions/ADR-073-journals-zero-persistence-vault-memory.md)
- [ADR-076](decisions/ADR-076-canon-quotation-and-citation-policy.md)
- [ADR-077](decisions/ADR-077-askesis-canon-scoped-retrieval.md)
- [ADR-078](decisions/ADR-078-discussion-sessions-stored-not-understood.md)
- [ADR-081](decisions/ADR-081-journals-companion-authored-instructions-and-grounding.md)
- [ADR-088](decisions/ADR-088-submit-and-share.md)

### @learning-loop

**Description:** SKUEL's Learning Loop — the development lens for PathStep, Exercise, UserEntry, Report, RevisedExercise, Interaction; every feature must strengthen a loop phase

**Architecture:**
- [LEARNING_LOOP_ARCHITECTURE.md](architecture/LEARNING_LOOP_ARCHITECTURE.md)

**Patterns (Additional):**
- [REPORT_ARCHITECTURE.md](architecture/REPORT_ARCHITECTURE.md)
- [KNOWLEDGE_APPLICATION_TRACKING.md](patterns/KNOWLEDGE_APPLICATION_TRACKING.md)

**ADRs:**
- [ADR-013](decisions/ADR-013-ku-uid-flat-identity.md)
- [ADR-038](decisions/ADR-038-content-sharing-model.md)
- [ADR-040](decisions/ADR-040-teacher-exercise-workflow.md)
- [ADR-043](decisions/ADR-043-intelligence-tier-toggle.md)
- [ADR-051](decisions/ADR-051-user-interaction-contract.md)
- [ADR-054](decisions/ADR-054-user-entry-unified-submissions.md)
- [ADR-069](decisions/ADR-069-extract-activities-pipeline-and-entry-report.md)
- [ADR-073](decisions/ADR-073-journals-zero-persistence-vault-memory.md)
- [ADR-088](decisions/ADR-088-submit-and-share.md)
- [ADR-091](decisions/ADR-091-one-door-for-curriculum.md)

### @neo4j-cypher-patterns

**Description:** Neo4j Cypher queries and SKUEL's graph patterns

**Patterns (Primary):**
- [query_architecture.md](patterns/query_architecture.md)
- [GRAPH_ACCESS_PATTERNS.md](patterns/GRAPH_ACCESS_PATTERNS.md)
- [CYPHER_VS_APOC_STRATEGY.md](patterns/CYPHER_VS_APOC_STRATEGY.md)

**Patterns (Additional):**
- [CONTEXT_FIRST_RELATIONSHIP_PATTERN.md](patterns/CONTEXT_FIRST_RELATIONSHIP_PATTERN.md)
- [LATERAL_RELATIONSHIPS_VISUALIZATION.md](patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md)
- [QUERY_PATTERNS.md](patterns/QUERY_PATTERNS.md)
- [UNIFIED_RELATIONSHIP_SERVICE.md](patterns/UNIFIED_RELATIONSHIP_SERVICE.md)
- [KNOWLEDGE_APPLICATION_TRACKING.md](patterns/KNOWLEDGE_APPLICATION_TRACKING.md)
- [AURADB_MIGRATION_GUIDE.md](deployment/AURADB_MIGRATION_GUIDE.md)

**ADRs:**
- [ADR-037](decisions/ADR-037-lateral-relationships-visualization-phase5.md)
- [ADR-080](decisions/ADR-080-auradb-three-horizon-strategy.md)
- [ADR-086](decisions/ADR-086-universal-owns-and-attends-attendance.md)
- [ADR-087](decisions/ADR-087-status-guarded-conditional-writes.md)
- [ADR-089](decisions/ADR-089-instants-utc-days-in-a-zone.md)
- [ADR-013](decisions/ADR-013-ku-uid-flat-identity.md)
- [ADR-054](decisions/ADR-054-user-entry-unified-submissions.md)
- [ADR-064](decisions/ADR-064-neo4j-per-query-timeout.md)
- [ADR-068](decisions/ADR-068-openai-embeddings-now-bge-later.md)

### @prometheus-grafana

**Description:** Prometheus metrics and Grafana dashboards in SKUEL

**Other:**
- [README.md](/monitoring/README.md)

**ADRs:**
- [ADR-036](decisions/ADR-036-prometheus-primary-cache-pattern.md)
- [ADR-054](decisions/ADR-054-user-entry-unified-submissions.md)
- [ADR-063](decisions/ADR-063-llm-embeddings-sdk-ports.md)
- [ADR-080](decisions/ADR-080-auradb-three-horizon-strategy.md)

### @prompt-templates

**Description:** SKUEL's centralized LLM prompt template registry (PROMPT_REGISTRY) connecting services to templates

**ADRs:**
- [ADR-063](decisions/ADR-063-llm-embeddings-sdk-ports.md)
- [ADR-069](decisions/ADR-069-extract-activities-pipeline-and-entry-report.md)
- [ADR-073](decisions/ADR-073-journals-zero-persistence-vault-memory.md)
- [ADR-081](decisions/ADR-081-journals-companion-authored-instructions-and-grounding.md)
- [ADR-082](decisions/ADR-082-askesis-instruction-home-and-grounding.md)

### @pwa

**Description:** Progressive Web App — service worker, manifest, offline support, caching strategies

**Architecture:**
- [PWA_ARCHITECTURE.md](architecture/PWA_ARCHITECTURE.md)

**ADRs:**
- [ADR-050](decisions/ADR-050-pwa-mobile-strategy.md)

### @pydantic

**Description:** Pydantic V2 validation models

**Patterns (Primary):**
- [three_tier_type_system.md](patterns/three_tier_type_system.md)
- [API_VALIDATION_PATTERNS.md](patterns/API_VALIDATION_PATTERNS.md)

**Patterns (Additional):**
- [DOMAIN_PATTERNS_CATALOG.md](patterns/DOMAIN_PATTERNS_CATALOG.md)

**ADRs:**
- [ADR-035](decisions/ADR-035-tier-selection-guidelines.md)
- [ADR-092](decisions/ADR-092-one-model-one-reader.md)
- [ADR-066](decisions/ADR-066-typed-update-intents.md)

### @pytest

**Description:** SKUEL testing patterns - fixtures, async testing, mocking with Result[T]

**Patterns (Primary):**
- [TESTING_PATTERNS.md](patterns/TESTING_PATTERNS.md)

**Other:**
- [TESTING.md](/TESTING.md)

**Patterns (Additional):**
- [GRAPH_ACCESS_PATTERNS.md](patterns/GRAPH_ACCESS_PATTERNS.md)
- [SHARING_PATTERNS.md](patterns/SHARING_PATTERNS.md)

**ADRs:**
- [ADR-066](decisions/ADR-066-typed-update-intents.md)
- [ADR-087](decisions/ADR-087-status-guarded-conditional-writes.md)
- [ADR-086](decisions/ADR-086-universal-owns-and-attends-attendance.md)

### @python

**Description:** Python development patterns in SKUEL

**Patterns (Primary):**
- [three_tier_type_system.md](patterns/three_tier_type_system.md)
- [ASYNC_SYNC_DESIGN_PATTERN.md](patterns/ASYNC_SYNC_DESIGN_PATTERN.md)
- [protocol_architecture.md](patterns/protocol_architecture.md)

**Patterns (Additional):**
- [DOCSTRING_STANDARDS.md](patterns/DOCSTRING_STANDARDS.md)
- [DOMAIN_PATTERNS_CATALOG.md](patterns/DOMAIN_PATTERNS_CATALOG.md)
- [PROTOCOL_LSP_COMPLIANCE.md](patterns/PROTOCOL_LSP_COMPLIANCE.md)
- [event_driven_architecture.md](patterns/event_driven_architecture.md)
- [linter_rules.md](patterns/linter_rules.md)
- [MYPY_TYPE_SAFETY_PATTERNS.md](patterns/MYPY_TYPE_SAFETY_PATTERNS.md)
- [SERVICE_DOCSTRING_STYLE.md](patterns/SERVICE_DOCSTRING_STYLE.md)
- [LINTER_GUIDE.md](guides/LINTER_GUIDE.md)
- [UV_GUIDE.md](guides/UV_GUIDE.md)

**ADRs:**
- [ADR-035](decisions/ADR-035-tier-selection-guidelines.md)
- [ADR-092](decisions/ADR-092-one-model-one-reader.md)
- [ADR-066](decisions/ADR-066-typed-update-intents.md)
- [ADR-087](decisions/ADR-087-status-guarded-conditional-writes.md)

### @result-pattern

**Description:** Result[T] error handling pattern

**Patterns (Primary):**
- [ERROR_HANDLING.md](patterns/ERROR_HANDLING.md)
- [RETURN_TYPE_ERROR_PROPAGATION.md](patterns/RETURN_TYPE_ERROR_PROPAGATION.md)

**Patterns (Additional):**
- [error_handling_decorators.md](patterns/error_handling_decorators.md)
- [event_driven_architecture.md](patterns/event_driven_architecture.md)
- [ROUTE_DECORATOR_ARCHITECTURE.md](patterns/ROUTE_DECORATOR_ARCHITECTURE.md)

**ADRs:**
- [ADR-022](decisions/ADR-022-graph-native-authentication.md)

### @security

**Description:** Security posture, route checklist, and code review security checks

**Patterns (Primary):**
- [AUTH_PATTERNS.md](patterns/AUTH_PATTERNS.md)
- [OWNERSHIP_VERIFICATION.md](patterns/OWNERSHIP_VERIFICATION.md)

**Other:**
- [ROUTE_AUTH_REQUIREMENTS.md](security/ROUTE_AUTH_REQUIREMENTS.md)

**Patterns (Additional):**
- [ERROR_HANDLING.md](patterns/ERROR_HANDLING.md)
- [COOKIES_AND_CSRF.md](security/COOKIES_AND_CSRF.md)

**ADRs:**
- [ADR-022](decisions/ADR-022-graph-native-authentication.md)
- [ADR-070](decisions/ADR-070-bidirectional-vault-bridge.md)
- [ADR-075](decisions/ADR-075-local-agent-vault-transport.md)
- [ADR-085](decisions/ADR-085-ownership-read-enforcement-contract.md)
- [ADR-086](decisions/ADR-086-universal-owns-and-attends-attendance.md)
- [ADR-088](decisions/ADR-088-submit-and-share.md)
- [ADR-091](decisions/ADR-091-one-door-for-curriculum.md)

### @skuel-search-architecture

**Description:** SKUEL's unified search architecture and SearchRouter

**Architecture:**
- [SEARCH_ARCHITECTURE.md](architecture/SEARCH_ARCHITECTURE.md)

**Patterns (Primary):**
- [query_architecture.md](patterns/query_architecture.md)

**Other:**
- [SEARCH_SERVICE_METHODS.md](reference/SEARCH_SERVICE_METHODS.md)

**Patterns (Additional):**
- [search_service_pattern.md](patterns/search_service_pattern.md)

**ADRs:**
- [ADR-085](decisions/ADR-085-ownership-read-enforcement-contract.md)
- [ADR-088](decisions/ADR-088-submit-and-share.md)
- [ADR-023](decisions/ADR-023-curriculum-baseservice-migration.md)

### @skuel-ui

**Description:** SKUEL UI patterns — BasePage, components, navigation, sidebars, forms (self-contained)

**Patterns (Primary):**
- [UI_COMPONENT_PATTERNS.md](patterns/UI_COMPONENT_PATTERNS.md)

**Patterns (Additional):**
- [HIERARCHY_COMPONENTS_GUIDE.md](patterns/HIERARCHY_COMPONENTS_GUIDE.md)
- [API_VALIDATION_PATTERNS.md](patterns/API_VALIDATION_PATTERNS.md)

**ADRs:**
- [ADR-071](decisions/ADR-071-skuel-tailwind-component-layer.md)
- [ADR-072](decisions/ADR-072-server-rendered-inline-svg-icons.md)
- [ADR-044](decisions/ADR-044-neo4j-committed-architectural-choice.md)
- [ADR-090](decisions/ADR-090-one-link-per-fact-a-view-per-domain.md)

### @ui-browser

**Description:** SKUEL browser interactivity — HTMX for server communication + Alpine.js for client-side state

**Architecture:**
- [ALPINE_JS_ARCHITECTURE.md](architecture/ALPINE_JS_ARCHITECTURE.md)

**Patterns (Primary):**
- [UI_COMPONENT_PATTERNS.md](patterns/UI_COMPONENT_PATTERNS.md)
- [HTMX_ACCESSIBILITY_PATTERNS.md](patterns/HTMX_ACCESSIBILITY_PATTERNS.md)

**Patterns (Additional):**
- [FASTHTML_TYPE_HINTS_GUIDE.md](patterns/FASTHTML_TYPE_HINTS_GUIDE.md)
- [HTMX_ACCESSIBILITY_PATTERNS.md](patterns/HTMX_ACCESSIBILITY_PATTERNS.md)
- [HTMX_VERSION_STANDARDIZATION.md](guides/HTMX_VERSION_STANDARDIZATION.md)

**ADRs:**
- [ADR-071](decisions/ADR-071-skuel-tailwind-component-layer.md)

### @ui-css

**Description:** SKUEL CSS layer — Tailwind + ui.components (SKUEL-owned pure-Tailwind layer, ADR-071)

**Patterns (Primary):**
- [UI_COMPONENT_PATTERNS.md](patterns/UI_COMPONENT_PATTERNS.md)

**ADRs:**
- [ADR-071](decisions/ADR-071-skuel-tailwind-component-layer.md)
- [ADR-084](decisions/ADR-084-compact-font-size-tokens.md)

### @ui-error-handling

**Description:** Expert guide for UI error handling patterns and user feedback

**Patterns (Primary):**
- [ERROR_HANDLING.md](patterns/ERROR_HANDLING.md)

**Patterns (Additional):**
- [RETURN_TYPE_ERROR_PROPAGATION.md](patterns/RETURN_TYPE_ERROR_PROPAGATION.md)
- [error_handling_decorators.md](patterns/error_handling_decorators.md)

**ADRs:**
- [ADR-054](decisions/ADR-054-user-entry-unified-submissions.md)

### @ui-orchestrator

**Description:** Creating and wiring a UI Orchestrator to resolve Dependency Gravity in Hub pages

**Patterns (Primary):**
- [HUB_PAGE_PATTERN.md](patterns/HUB_PAGE_PATTERN.md)

**Patterns (Additional):**
- [UI_ORCHESTRATOR_PATTERN.md](patterns/UI_ORCHESTRATOR_PATTERN.md)
- [ADMIN_DASHBOARD_ARCHITECTURE.md](architecture/ADMIN_DASHBOARD_ARCHITECTURE.md)

### @user-context-intelligence

**Description:** UserContextIntelligence - central cross-domain intelligence hub

**Architecture:**
- [UNIFIED_USER_ARCHITECTURE.md](architecture/UNIFIED_USER_ARCHITECTURE.md)

**Intelligence:**
- [USER_CONTEXT_INTELLIGENCE.md](intelligence/USER_CONTEXT_INTELLIGENCE.md)

**Patterns (Additional):**
- [CONTEXT_FIRST_RELATIONSHIP_PATTERN.md](patterns/CONTEXT_FIRST_RELATIONSHIP_PATTERN.md)

**ADRs:**
- [ADR-030](decisions/ADR-030-usercontext-file-consolidation.md)
- [ADR-021](decisions/ADR-021-user-context-intelligence-modularization.md)
- [ADR-030](decisions/ADR-030-dual-track-assessment-pattern.md)
- [ADR-059](decisions/ADR-059-askesis-engagement-alignment.md)
- [ADR-091](decisions/ADR-091-one-door-for-curriculum.md)

### @vis-network

**Description:** Expert guide to Vis.js Network for interactive graph visualization in SKUEL. Use when visualizing lateral relationships, building force-directed graphs, creating relationship network diagrams, or when the user mentions vis.js, graph visualization, relationship networks, interactive graphs, or lateral relationships.

**Architecture:**
- [RELATIONSHIPS_ARCHITECTURE.md](architecture/RELATIONSHIPS_ARCHITECTURE.md)

**Patterns (Primary):**
- [LATERAL_RELATIONSHIPS_VISUALIZATION.md](patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md)

**Patterns (Additional):**
- [LATERAL_RELATIONSHIPS_VISUALIZATION.md](patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md)

**ADRs:**
- [ADR-037](decisions/ADR-037-lateral-relationships-visualization-phase5.md)

### @zpd

**Description:** SKUEL's Zone of Proximal Development — readiness scoring, blocking gaps, compound evidence, recommended actions, ZPD snapshots (the pedagogical gravity well)

**Other:**
- [zpd.md](user-guides/zpd.md)

**ADRs:**
- [ADR-046](decisions/ADR-046-activity-domains-not-ku-subtypes.md)
- [ADR-069](decisions/ADR-069-extract-activities-pipeline-and-entry-report.md)

---

## By Document Category

For each documentation category, this section shows which skills are relevant.

### Architecture Docs

- [ALPINE_JS_ARCHITECTURE.md](architecture/ALPINE_JS_ARCHITECTURE.md) → @chartjs, @ui-browser
- [CURRICULUM_GROUPING_PATTERNS.md](architecture/CURRICULUM_GROUPING_PATTERNS.md) → @curriculum-domains
- [ENTITY_TYPE_ARCHITECTURE.md](architecture/ENTITY_TYPE_ARCHITECTURE.md) → @activity-domains
- [JOURNALS_DOMAIN_ARCHITECTURE.md](architecture/JOURNALS_DOMAIN_ARCHITECTURE.md) → @journals
- [LEARNING_LOOP_ARCHITECTURE.md](architecture/LEARNING_LOOP_ARCHITECTURE.md) → @learning-loop
- [PWA_ARCHITECTURE.md](architecture/PWA_ARCHITECTURE.md) → @pwa
- [RELATIONSHIPS_ARCHITECTURE.md](architecture/RELATIONSHIPS_ARCHITECTURE.md) → @vis-network
- [SEARCH_ARCHITECTURE.md](architecture/SEARCH_ARCHITECTURE.md) → @skuel-search-architecture
- [UNIFIED_USER_ARCHITECTURE.md](architecture/UNIFIED_USER_ARCHITECTURE.md) → @user-context-intelligence

### Intelligence Docs

- [INTELLIGENCE_SERVICES_INDEX.md](intelligence/INTELLIGENCE_SERVICES_INDEX.md) → @base-ai-service, @base-analytics-service
- [USER_CONTEXT_INTELLIGENCE.md](intelligence/USER_CONTEXT_INTELLIGENCE.md) → @user-context-intelligence

### Pattern Docs

- [API_VALIDATION_PATTERNS.md](patterns/API_VALIDATION_PATTERNS.md) → @pydantic, @skuel-ui
- [ASYNC_SYNC_DESIGN_PATTERN.md](patterns/ASYNC_SYNC_DESIGN_PATTERN.md) → @python
- [AUTH_PATTERNS.md](patterns/AUTH_PATTERNS.md) → @security
- [CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md](patterns/CONFIGURATION_DRIVEN_SERVICE_ARCHITECTURE.md) → @base-analytics-service
- [CONTEXT_FIRST_RELATIONSHIP_PATTERN.md](patterns/CONTEXT_FIRST_RELATIONSHIP_PATTERN.md) → @neo4j-cypher-patterns, @user-context-intelligence
- [CYPHER_VS_APOC_STRATEGY.md](patterns/CYPHER_VS_APOC_STRATEGY.md) → @neo4j-cypher-patterns
- [DOCSTRING_STANDARDS.md](patterns/DOCSTRING_STANDARDS.md) → @docs-skills-evolution, @python
- [DOMAIN_PATTERNS_CATALOG.md](patterns/DOMAIN_PATTERNS_CATALOG.md) → @pydantic, @python
- [DOMAIN_ROUTE_CONFIG_PATTERN.md](patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md) → @domain-route-config, @fasthtml
- [ERROR_HANDLING.md](patterns/ERROR_HANDLING.md) → @result-pattern, @security, @ui-error-handling
- [FASTHTML_ROUTE_REGISTRATION.md](patterns/FASTHTML_ROUTE_REGISTRATION.md) → @domain-route-config, @fasthtml
- [FASTHTML_TYPE_HINTS_GUIDE.md](patterns/FASTHTML_TYPE_HINTS_GUIDE.md) → @fasthtml, @ui-browser
- [GRAPH_ACCESS_PATTERNS.md](patterns/GRAPH_ACCESS_PATTERNS.md) → @neo4j-cypher-patterns, @pytest
- [HIERARCHY_COMPONENTS_GUIDE.md](patterns/HIERARCHY_COMPONENTS_GUIDE.md) → @skuel-ui
- [HTMX_ACCESSIBILITY_PATTERNS.md](patterns/HTMX_ACCESSIBILITY_PATTERNS.md) → @accessibility-guide, @ui-browser
- [HUB_PAGE_PATTERN.md](patterns/HUB_PAGE_PATTERN.md) → @ui-orchestrator
- [INSIGHT_ACTION_TRACKING.md](patterns/INSIGHT_ACTION_TRACKING.md) → @chartjs
- [KNOWLEDGE_APPLICATION_TRACKING.md](patterns/KNOWLEDGE_APPLICATION_TRACKING.md) → @activity-domains, @learning-loop, @neo4j-cypher-patterns
- [LATERAL_RELATIONSHIPS_VISUALIZATION.md](patterns/LATERAL_RELATIONSHIPS_VISUALIZATION.md) → @neo4j-cypher-patterns, @vis-network
- [MYPY_TYPE_SAFETY_PATTERNS.md](patterns/MYPY_TYPE_SAFETY_PATTERNS.md) → @python
- [OWNERSHIP_VERIFICATION.md](patterns/OWNERSHIP_VERIFICATION.md) → @activity-domains, @curriculum-domains, @security
- [PROTOCOL_LSP_COMPLIANCE.md](patterns/PROTOCOL_LSP_COMPLIANCE.md) → @python
- [QUERY_PATTERNS.md](patterns/QUERY_PATTERNS.md) → @neo4j-cypher-patterns
- [RETURN_TYPE_ERROR_PROPAGATION.md](patterns/RETURN_TYPE_ERROR_PROPAGATION.md) → @result-pattern, @ui-error-handling
- [ROUTE_DECORATOR_ARCHITECTURE.md](patterns/ROUTE_DECORATOR_ARCHITECTURE.md) → @domain-route-config, @fasthtml, @result-pattern
- [ROUTE_FACTORIES.md](patterns/ROUTE_FACTORIES.md) → @domain-route-config, @fasthtml
- [ROUTE_NAMING_CONVENTION.md](patterns/ROUTE_NAMING_CONVENTION.md) → @fasthtml
- [SERVICE_CONSOLIDATION_PATTERNS.md](patterns/SERVICE_CONSOLIDATION_PATTERNS.md) → @activity-domains, @base-analytics-service
- [SERVICE_DOCSTRING_STYLE.md](patterns/SERVICE_DOCSTRING_STYLE.md) → @python
- [SHARING_PATTERNS.md](patterns/SHARING_PATTERNS.md) → @pytest
- [STANDALONE_SERVICE_PATTERN.md](patterns/STANDALONE_SERVICE_PATTERN.md) → @base-analytics-service
- [TESTING_PATTERNS.md](patterns/TESTING_PATTERNS.md) → @pytest
- [UI_COMPONENT_PATTERNS.md](patterns/UI_COMPONENT_PATTERNS.md) → @accessibility-guide, @skuel-ui, @ui-browser, @ui-css
- [UI_ORCHESTRATOR_PATTERN.md](patterns/UI_ORCHESTRATOR_PATTERN.md) → @ui-orchestrator
- [UNIFIED_RELATIONSHIP_SERVICE.md](patterns/UNIFIED_RELATIONSHIP_SERVICE.md) → @base-analytics-service, @neo4j-cypher-patterns
- [error_handling_decorators.md](patterns/error_handling_decorators.md) → @result-pattern, @ui-error-handling
- [event_driven_architecture.md](patterns/event_driven_architecture.md) → @python, @result-pattern
- [linter_rules.md](patterns/linter_rules.md) → @python
- [protocol_architecture.md](patterns/protocol_architecture.md) → @python
- [query_architecture.md](patterns/query_architecture.md) → @neo4j-cypher-patterns, @skuel-search-architecture
- [search_service_pattern.md](patterns/search_service_pattern.md) → @base-analytics-service, @skuel-search-architecture
- [three_tier_type_system.md](patterns/three_tier_type_system.md) → @pydantic, @python

### ADRs (Architecture Decision Records)

- [ADR-003](decisions/ADR-003-journals-service-query.md) → @journals
- [ADR-013](decisions/ADR-013-ku-uid-flat-identity.md) → @curriculum-domains, @learning-loop, @neo4j-cypher-patterns
- [ADR-020](decisions/ADR-020-fasthtml-route-registration-pattern.md) → @domain-route-config, @fasthtml
- [ADR-021](decisions/ADR-021-user-context-intelligence-modularization.md) → @user-context-intelligence
- [ADR-022](decisions/ADR-022-graph-native-authentication.md) → @result-pattern, @security
- [ADR-023](decisions/ADR-023-curriculum-baseservice-migration.md) → @curriculum-domains, @skuel-search-architecture
- [ADR-024](decisions/ADR-024-base-intelligence-service-migration.md) → @base-ai-service, @base-analytics-service
- [ADR-030](decisions/ADR-030-dual-track-assessment-pattern.md) → @base-analytics-service, @user-context-intelligence
- [ADR-030](decisions/ADR-030-usercontext-file-consolidation.md) → @user-context-intelligence
- [ADR-031](decisions/ADR-031-baseservice-mixin-decomposition.md) → @base-analytics-service
- [ADR-035](decisions/ADR-035-tier-selection-guidelines.md) → @pydantic, @python
- [ADR-036](decisions/ADR-036-prometheus-primary-cache-pattern.md) → @prometheus-grafana
- [ADR-037](decisions/ADR-037-lateral-relationships-visualization-phase5.md) → @neo4j-cypher-patterns, @vis-network
- [ADR-038](decisions/ADR-038-content-sharing-model.md) → @learning-loop
- [ADR-040](decisions/ADR-040-teacher-exercise-workflow.md) → @learning-loop
- [ADR-043](decisions/ADR-043-intelligence-tier-toggle.md) → @base-ai-service, @learning-loop
- [ADR-044](decisions/ADR-044-neo4j-committed-architectural-choice.md) → @activity-domains, @skuel-ui
- [ADR-046](decisions/ADR-046-activity-domains-not-ku-subtypes.md) → @zpd
- [ADR-050](decisions/ADR-050-pwa-mobile-strategy.md) → @pwa
- [ADR-051](decisions/ADR-051-user-interaction-contract.md) → @learning-loop
- [ADR-052](decisions/ADR-052-firefly-iii-finance-integration.md) → @docker
- [ADR-054](decisions/ADR-054-user-entry-unified-submissions.md) → @journals, @learning-loop, @neo4j-cypher-patterns, @prometheus-grafana, @ui-error-handling
- [ADR-056](decisions/ADR-056-service-layer-label-split.md) → @activity-domains
- [ADR-059](decisions/ADR-059-askesis-engagement-alignment.md) → @user-context-intelligence
- [ADR-063](decisions/ADR-063-llm-embeddings-sdk-ports.md) → @base-ai-service, @prometheus-grafana, @prompt-templates
- [ADR-064](decisions/ADR-064-neo4j-per-query-timeout.md) → @neo4j-cypher-patterns
- [ADR-066](decisions/ADR-066-typed-update-intents.md) → @activity-domains, @domain-route-config, @pydantic, @pytest, @python
- [ADR-068](decisions/ADR-068-openai-embeddings-now-bge-later.md) → @neo4j-cypher-patterns
- [ADR-069](decisions/ADR-069-extract-activities-pipeline-and-entry-report.md) → @learning-loop, @prompt-templates, @zpd
- [ADR-070](decisions/ADR-070-bidirectional-vault-bridge.md) → @journals, @security
- [ADR-071](decisions/ADR-071-skuel-tailwind-component-layer.md) → @fasthtml, @skuel-ui, @ui-browser, @ui-css
- [ADR-072](decisions/ADR-072-server-rendered-inline-svg-icons.md) → @skuel-ui
- [ADR-073](decisions/ADR-073-journals-zero-persistence-vault-memory.md) → @journals, @learning-loop, @prompt-templates
- [ADR-074](decisions/ADR-074-post-persist-embedding-events.md) → @base-ai-service
- [ADR-075](decisions/ADR-075-local-agent-vault-transport.md) → @security
- [ADR-076](decisions/ADR-076-canon-quotation-and-citation-policy.md) → @journals
- [ADR-077](decisions/ADR-077-askesis-canon-scoped-retrieval.md) → @journals
- [ADR-078](decisions/ADR-078-discussion-sessions-stored-not-understood.md) → @journals
- [ADR-080](decisions/ADR-080-auradb-three-horizon-strategy.md) → @base-analytics-service, @neo4j-cypher-patterns, @prometheus-grafana
- [ADR-081](decisions/ADR-081-journals-companion-authored-instructions-and-grounding.md) → @journals, @prompt-templates
- [ADR-082](decisions/ADR-082-askesis-instruction-home-and-grounding.md) → @prompt-templates
- [ADR-084](decisions/ADR-084-compact-font-size-tokens.md) → @ui-css
- [ADR-085](decisions/ADR-085-ownership-read-enforcement-contract.md) → @security, @skuel-search-architecture
- [ADR-086](decisions/ADR-086-universal-owns-and-attends-attendance.md) → @activity-domains, @neo4j-cypher-patterns, @pytest, @security
- [ADR-087](decisions/ADR-087-status-guarded-conditional-writes.md) → @activity-domains, @neo4j-cypher-patterns, @pytest, @python
- [ADR-088](decisions/ADR-088-submit-and-share.md) → @journals, @learning-loop, @security, @skuel-search-architecture
- [ADR-089](decisions/ADR-089-instants-utc-days-in-a-zone.md) → @neo4j-cypher-patterns
- [ADR-090](decisions/ADR-090-one-link-per-fact-a-view-per-domain.md) → @activity-domains, @skuel-ui
- [ADR-091](decisions/ADR-091-one-door-for-curriculum.md) → @curriculum-domains, @learning-loop, @security, @user-context-intelligence
- [ADR-092](decisions/ADR-092-one-model-one-reader.md) → @pydantic, @python

---

## Statistics

- **Total skills:** 30
- **Architecture docs:** 9 docs linked to skills
- **Intelligence docs:** 2 docs linked to skills
- **Pattern docs:** 42 docs linked to skills
- **ADRs:** 50 ADRs linked to skills

---

## Maintenance

**When to Update:**
- After adding a new skill
- After creating a new pattern doc
- After writing a new ADR
- After updating skills_metadata.yaml

**How to Update:**
```bash
uv run python scripts/generate_cross_reference_index.py
```

**Related Files:**
- `.claude/skills/skills_metadata.yaml` - Machine-readable metadata
- `docs/patterns/*.md` - Pattern doc frontmatter
- `scripts/generate_cross_reference_index.py` - This generator script
