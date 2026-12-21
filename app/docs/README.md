---
title: SKUEL Documentation Hub
created: 2025-10-17
updated: 2026-12-21
status: active
audience: all
tags: [documentation, index, hub, architecture, patterns]
---

# SKUEL Documentation Hub

> **⚠️ SINGLE SOURCE OF TRUTH FOR TECHNICAL DOCUMENTATION**
>
> This directory (`/docs/`) is the **ONLY** location for technical, architectural, and developer documentation. Do NOT reference or create technical docs elsewhere.
>
> **Note:** `/home/mike/0bsidian/skuel/docs/` contains Knowledge Unit (KU) **content** for the knowledge graph - learning materials about topics like investment, life, environment, etc. It is NOT technical documentation.

**Last Updated:** 2026-03-03
**Document Index:** [INDEX.md](INDEX.md) — hand-maintained and curated, not a full listing

---

## Quick Navigation

**Start here:**
- **[INDEX.md](INDEX.md)** - Curated document index with tables by category
- **[CLAUDE.md](/CLAUDE.md)** - Main instructions for Claude/AI assistants

**By role:**
- **New to SKUEL?** → [Architecture](architecture/ENTITY_TYPE_ARCHITECTURE.md)
- **Adding a feature?** → [Entity Type Architecture](architecture/ENTITY_TYPE_ARCHITECTURE.md)
- **Writing queries?** → [Query Architecture](patterns/query_architecture.md)
- **Working with relationships?** → [Unified Relationship Service](patterns/UNIFIED_RELATIONSHIP_SERVICE.md)

---

## Documentation Categories

| Category | Description | Key Documents |
|----------|-------------|---------------|
| **[architecture/](architecture/)** | System design, domain structure | [Entity Type Architecture](architecture/ENTITY_TYPE_ARCHITECTURE.md), [Report Architecture](architecture/REPORT_ARCHITECTURE.md) |
| **[patterns/](patterns/)** | Implementation patterns, coding standards | [Query Architecture](patterns/query_architecture.md), [Error Handling](patterns/ERROR_HANDLING.md) |
| **[decisions/](decisions/)** | Architecture Decision Records (ADRs) | [ADR-015 MEGA-QUERY](decisions/ADR-015-mega-query-rich-queries-completion.md), [ADR-016 Context Builder](decisions/ADR-016-context-builder-decomposition.md) |
| **[dsl/](dsl/)** | Activity DSL specification | [DSL Specification](dsl/DSL_SPECIFICATION.md), [DSL Usage Guide](dsl/DSL_USAGE_GUIDE.md) |
| **[guides/](guides/)** | Step-by-step implementation guides | [BaseService Quick Start](guides/BASESERVICE_QUICK_START.md), [Protocol Implementation](guides/PROTOCOL_IMPLEMENTATION_GUIDE.md) |
| **[reference/](reference/)** | Templates, checklists | [Protocol Reference](reference/PROTOCOL_REFERENCE.md) |
| **[intelligence/](intelligence/)** | Intelligence services & AI features | [Intelligence Services Index](intelligence/INTELLIGENCE_SERVICES_INDEX.md) |
| **[technical_debt/](technical_debt/)** | Known limitations | [MyPy Backend Limitations](technical_debt/MYPY_BACKEND_LIMITATIONS.md) |
| **[domains/](domains/)** | Domain-specific documentation | Individual domain guides |
| **[migrations/](migrations/)** | Migration guides | Schema and data migrations |
| **[user-guides/](user-guides/)** | User-facing documentation | End-user help and guides |

---

## Current Architecture (March 2026)

### Core Patterns

| Pattern | Documentation | Status |
|---------|---------------|--------|
| **Entity Type Architecture** | [ENTITY_TYPE_ARCHITECTURE.md](architecture/ENTITY_TYPE_ARCHITECTURE.md) | Active |
| **6 Activity Domains** | Tasks, Goals, Habits, Events, Choices, Principles | Active |
| **UnifiedRelationshipService** | [UNIFIED_RELATIONSHIP_SERVICE.md](patterns/UNIFIED_RELATIONSHIP_SERVICE.md) | Active (6 domains) |
| **MEGA-QUERY** | [ADR-015](decisions/ADR-015-mega-query-rich-queries-completion.md) | Active |
| **Context Builder Decomposition** | [ADR-016](decisions/ADR-016-context-builder-decomposition.md) | Active |
| **One Model, One Reader** | [MODEL_ARCHITECTURE.md](architecture/MODEL_ARCHITECTURE.md), [ADR-092](decisions/ADR-092-one-model-one-reader.md) | Active |
| **Result[T] Error Handling** | [ERROR_HANDLING.md](patterns/ERROR_HANDLING.md) | Active |

### Key Files

| Component | Location |
|-----------|----------|
| MEGA-QUERY | `/adapters/persistence/neo4j/user_context_queries.py` |
| Context Builder | `/core/services/user/user_context_builder.py` |
| Domain Configs | `/core/models/relationship_registry.py` |
| UnifiedRelationshipService | `/core/services/relationships/unified_relationship_service.py` |
| EntityType / NonEntityDomain Enums | `/core/models/enums/entity_enums.py` |

---

## Recent ADRs

| ADR | Title | Date |
|-----|-------|------|
| [ADR-050](decisions/ADR-050-pwa-mobile-strategy.md) | PWA Mobile Strategy | March 2026 |
| [ADR-042](decisions/ADR-042-privacy-as-first-class-citizen.md) | Privacy as First-Class Citizen | March 2026 |
| [ADR-041](decisions/ADR-041-unified-ku-model.md) | Unified Ku Model | February 2026 |
| [ADR-040](decisions/ADR-040-teacher-exercise-workflow.md) | Teacher Exercise Workflow | February 2026 |
| [ADR-038](decisions/ADR-038-content-sharing-model.md) | Content Sharing Model | February 2026 |

See [decisions/](decisions/) for all ADRs.

---

## Documentation Standards

### YAML Frontmatter

```yaml
---
title: Document Title
updated: 2025-12-04
status: current
category: patterns
tags: [tag1, tag2]
related: [other_doc.md]
---
```

**`updated:` is machine-maintained — never edit it by hand.** The pre-commit hook
(`scripts/stamp_docs_updated.py`) rewrites it on every staged doc, and
`./dev health-updated` fails when a doc's stamp has rotted past a merge-latency
window or is missing entirely. A doc created without frontmatter gets the block and
the key created for it at commit time. Hand-editing the field is at best a no-op and
at worst a lie the guard will catch. See
[tools/HEALTH_CHECKS.md § 7](tools/HEALTH_CHECKS.md).

The other keys are authored, and each is optional where it does not apply — `title:`
and `category:` on reference material, `related_skills:` where a skill covers the
doc (the cross-reference validator reads that one). A document carrying only
`updated:` is a normal, valid document.

### Status Values

| Status | Meaning |
|--------|---------|
| `current` | Active, maintained |
| `active` | In use |
| `superseded` | Replaced by newer pattern |
| `archived` | Historical reference |

### File Naming Convention

**Purpose:** File names signal document scope and importance through casing.

| Casing | When to Use | Examples |
|--------|-------------|----------|
| **UPPERCASE** | Major reference docs, complete guides, architecture overviews | `ENTITY_TYPE_ARCHITECTURE.md`, `ERROR_HANDLING.md`, `SIMPLE_SEARCH_SETUP_GUIDE.md` |
| **lowercase** | Specific patterns, tactical guides, focused topics | `query_architecture.md`, `search_service_pattern.md`, `protocol_architecture.md` |

**Directory Patterns:**
- `/architecture/` - Mostly UPPERCASE (major system design docs)
- `/guides/` - All UPPERCASE (comprehensive step-by-step guides)
- `/patterns/` - Mixed (UPPERCASE for major patterns, lowercase for specific implementations)
- `/reference/` - Mostly UPPERCASE (canonical references)

**Guidelines:**
- **UPPERCASE** signals: "This is a major reference document covering a broad topic"
- **lowercase** signals: "This is a focused implementation pattern or specific guide"
- Consistency within a category is more important than rigid rules
- When in doubt, match the predominant pattern in that directory

---

## Finding Information

### By Task

| Task | Start Here |
|------|------------|
| Add new entity type | [ENTITY_TYPE_ARCHITECTURE.md](architecture/ENTITY_TYPE_ARCHITECTURE.md) |
| Add relationships | [UNIFIED_RELATIONSHIP_SERVICE.md](patterns/UNIFIED_RELATIONSHIP_SERVICE.md) |
| Write Cypher queries | [query_architecture.md](patterns/query_architecture.md) |
| Handle errors | [ERROR_HANDLING.md](patterns/ERROR_HANDLING.md) |
| Create service | [BASESERVICE_QUICK_START.md](guides/BASESERVICE_QUICK_START.md) |
| Understand UserContext | [UNIFIED_USER_ARCHITECTURE.md](architecture/UNIFIED_USER_ARCHITECTURE.md) |

### By Component

| Component | Documentation |
|-----------|---------------|
| Tasks | Part of 6 Activity Domains - see [relationship_registry.py](/core/models/relationship_registry.py) |
| Goals | Part of 6 Activity Domains |
| Habits | Part of 6 Activity Domains |
| Events | Part of 6 Activity Domains |
| Choices | Part of 6 Activity Domains |
| Principles | Part of 6 Activity Domains |
| KU/PS/LP/MOC | Curriculum domains - [CURRICULUM_GROUPING_PATTERNS.md](architecture/CURRICULUM_GROUPING_PATTERNS.md) |
| Finance | Standalone - NOT an Activity Domain |

---

## External Resources

- **Main Codebase:** `/home/mike/skuel/app/`
- **Infrastructure:** `/home/mike/skuel/infrastructure/` (Neo4j and future services)
- **CLAUDE.md:** `/CLAUDE.md`
- **FastHTML Docs:** `/docs/llms.txt/fasthtml-llms.txt` (359KB)
- **MonsterUI Docs:** `/docs/llms.txt/monsterui_4_llms.txt`
- **DaisyUI Docs (legacy reference):** `/docs/Daisyui_llms.txt` (62KB)

---

**See [INDEX.md](INDEX.md) for the curated document listing.**
