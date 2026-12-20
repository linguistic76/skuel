# SKUEL

**Knowledge-Centric Productivity Platform**

SKUEL is a knowledge graph-based productivity system built on the principle that **knowledge is the fertile soil from which all productivity grows**. Every task, habit, goal, and decision connects to and enriches your understanding.

> **Philosophy**: All operations begin with knowledge discovery or application. Your productivity emerges from deep understanding, not shallow task management.

---

## Quick Start

### Prerequisites

- Python 3.15
- uv (package manager)
- Neo4j — a hosted AuraDB Free instance, or the local Docker sandbox at the calendar release pinned in `../infrastructure/docker-compose.yml` (ADR-067 § 3a); see step 3
- Node.js (for frontend assets)

### 1. Install Dependencies

```bash
uv sync
npm install
```

### 2. Configure Environment

Non-secret config lives in `app/.env` (gitignored). Credentials are read via `get_credential()`, which resolves them through the backend `SKUEL_CREDENTIAL_BACKEND` selects:

| Backend | Selector | Where credentials sit | When to pick it |
|---|---|---|---|
| **OS keychain** | `keyring` (the default) | libsecret / macOS Keychain / Windows Credential Locker | Desktop dev — no plaintext on disk |
| **Process environment** (read-only) | `env` | Whatever starts the process; on the droplet, `/opt/skuel/secrets.env` loaded by compose | Headless — droplet, CI, ssh, no keychain daemon |

There is no third value: an unrecognised selector is refused at boot rather than resolved to a fallback.

The `.env.example` template lists every credential the app reads (marked `[SECRET]`) and every non-secret config key. Do not paste real credentials into `.env` — leave the `[SECRET]` lines blank there and load them into the active backend.

**First-time setup (keychain path):**

```bash
cp app/.env.example app/.env
$EDITOR app/.env                           # non-secret config; SKUEL_CREDENTIAL_BACKEND=keyring is the default
uv run python -m core.config               # interactive: writes credentials into the keychain
```

**Migrating an older `.env` that still has credentials in it:**

```bash
uv run python scripts/migrate_secrets_to_keychain.py
```

It reads `~/.config/skuel/secrets.env` and `app/.env` (the latter filtered to credential names, so non-secret config stays put), diffs both against the keychain, and prompts before writing. `app/.env` is only read — never rewritten or deleted; delete the credential lines yourself once the keychain has them. Idempotent.

**Docker note:** Docker Compose interpolates `${VAR}` directly from a `.env`-shaped file, bypassing `get_credential()`. The two keys it needs for the local Neo4j sandbox (`NEO4J_AUTH`, `NEO4J_PASSWORD`) are kept in `~/.config/skuel/secrets.env` (mode 0600, loaded by `app/.envrc`) for that reason alone — it is not a credential backend, and nothing selects it. To run docker-compose with keychain-only credentials, use `./scripts/dev/with-secrets docker compose up`.

**Missing-credential behavior:** every credential the active intelligence tier needs is required at boot, not request time. Anything missing fails the bootstrap with a clear error. If the app starts, the credentials it needs are present.

See [`docs/roadmap/done/secrets-out-of-worktree.md`](docs/roadmap/done/secrets-out-of-worktree.md) for the credential backend layout and where each key lives.

### 3. Neo4j Infrastructure

Daily development connects to **AuraDB Free**: set `NEO4J_URI` and `NEO4J_USERNAME` in `app/.env` from the Aura console, and store the AuraDB `NEO4J_PASSWORD` in your active credential backend (note that `app/.env.example` defaults to `neo4j://localhost:7687` / `neo4j` for the local sandbox — see [`docs/deployment/AURADB_MIGRATION_GUIDE.md`](docs/deployment/AURADB_MIGRATION_GUIDE.md) for AuraDB setup and credentials).

To run the opt-in local Docker Neo4j sandbox instead, first set `NEO4J_AUTH` for the container (in `~/.config/skuel/secrets.env` with mode `0600` loaded via `direnv allow`, or exported in your shell) before starting it:

```bash
export NEO4J_AUTH="neo4j/<sandbox-password>"
./dev up-neo4j          # Start local Docker Neo4j sandbox
```

`./dev up-neo4j` does not change `NEO4J_URI` or the credential backend — with the default `keyring` backend, `get_credential("NEO4J_PASSWORD")` still returns the stored AuraDB password. To point the app and CLI commands at the local sandbox for a shell session without touching `app/.env` or the OS keychain:

```bash
export SKUEL_CREDENTIAL_BACKEND=env
export NEO4J_URI=neo4j://127.0.0.1:7687
export NEO4J_USERNAME=neo4j
export NEO4J_PASSWORD="<sandbox-password>"   # matches NEO4J_AUTH
./dev neo4j-identity                         # confirm the local sandbox answers
```

Unset those four variables (or open a fresh shell) to switch back to AuraDB via `app/.env` and the OS keychain.

Alternatively, start both the app and local Neo4j via Docker Compose:

```bash
docker compose up -d
```

### 4. Run SKUEL

Choose one of the following:

**Option A: Local Development (Recommended)**
```bash
uv run python main.py
```

**Option B: Docker**
```bash
docker compose up -d                          # Neo4j + App
docker compose --profile monitoring up -d     # + Prometheus + Grafana
```

**Option C: Production**
```bash
docker compose -f docker-compose.production.yml up -d
```

### 5. Access the Application

Open your browser to: `http://localhost:8000`

---

## Architecture Overview

### Core Architecture Map

Start with **[`CORE_ARCHITECTURE_MAP.md`](docs/architecture/CORE_ARCHITECTURE_MAP.md)** for the plain-English overview of SKUEL's five core pillars and what is parked as Secondary / Later:

```
┌─────────────────────────────────────────────────────────────────────────┐
│                          FIVE CORE PILLARS                              │
│  1. Files & Knowledge Graph   Markdown + YAML → Neo4j (Ku, PathStep)    │
│  2. Activity Domains (7)      Tasks • Events • Goals • Habits           │
│                               Choices • Principles • Journals           │
│                               (+ 6 step-owned Activity Templates)       │
│  3. Entry Capture             UserEntry (universal user-authored entry) │
│  4. Learning Step & Loop      PathStep anchors:                         │
│                               Exercise → UserEntry → EntryReport →      │
│                               RevisedExercise                           │
│  5. Sharing                   Submit (private feedback — teacher / AI)  │
│                               Share  (opt-in people / group access)     │
├─────────────────────────────────────────────────────────────────────────┤
│  SECONDARY / LATER            LearningPath • LifePath • Askesis         │
│                               UserContext • Analytics • ActivityReport  │
│                               Forms • Resource • Interaction            │
│                               Groups • Calendar • Finance • Search      │
└─────────────────────────────────────────────────────────────────────────┘
```

For full technical reference across all **25 EntityTypes**, see [`ENTITY_TYPE_ARCHITECTURE.md`](docs/architecture/ENTITY_TYPE_ARCHITECTURE.md), [`SEVEN_SUBSYSTEMS.md`](docs/architecture/SEVEN_SUBSYSTEMS.md), [`THREE_LAYER_LENS.md`](docs/architecture/THREE_LAYER_LENS.md), and [ADR-055](docs/decisions/ADR-055-architectural-lenses.md).

### System Architecture Layers

```
External World (HTTP/Files)
        ↓
┌─────────────────────────────────────────────────────────────┐
│                    INBOUND LAYER                            │
│  Routes (FastHTML) → Pydantic Validation → @boundary_handler│
│  Location: /adapters/inbound/                               │
│  Pattern: Factory → API + Intelligence + UI                 │
└─────────────────────────────────────────────────────────────┘
        ↓ Services Container
┌─────────────────────────────────────────────────────────────┐
│                    SERVICE LAYER                            │
│  Business Logic with Protocol Dependencies                  │
│  Location: /core/services/                                  │
│  Returns: Result[T] for all operations                      │
└─────────────────────────────────────────────────────────────┘
        ↓ Protocol Interfaces
┌─────────────────────────────────────────────────────────────┐
│                    DOMAIN LAYER                             │
│  Pure Domain Models (Frozen Dataclasses)                    │
│  Location: /core/models/                                    │
│  Pattern: Pydantic edge → frozen model (ADR-092)            │
└─────────────────────────────────────────────────────────────┘
        ↓ Backend Protocols
┌─────────────────────────────────────────────────────────────┐
│                    PERSISTENCE LAYER                        │
│  Universal Backends with Protocol Implementation            │
│  Location: /adapters/persistence/                           │
│  Storage: Neo4j Graph Database                              │
└─────────────────────────────────────────────────────────────┘
```

---

## Project Structure

```
skuel/app/
├── core/                      # Domain models, ports, services, events, utils
│   ├── models/                #   Domain models (frozen dataclasses + requests)
│   ├── ports/                 #   Protocol interfaces
│   ├── services/              #   Business logic (protocol-based)
│   └── utils/                 #   Shared utilities (Result[T], UID grammar, etc.)
├── adapters/                  # External interfaces
│   ├── inbound/               #   Routes (FastHTML API + UI)
│   ├── persistence/           #   Database backends (Neo4j + pure Cypher)
│   ├── external/              #   LLM, embeddings, and audio adapters
│   └── outbound/              #   Email delivery, document renderers, Firefly client
├── ui/                        # Server-rendered FastHTML UI components & layouts
├── services_bootstrap/        # Composition root (wires backends, services, events)
├── static/                    # Frontend assets (CSS, JS, PWA)
├── docs/                      # Documentation (PRIMARY)
│   ├── architecture/          #   System architecture & Core Architecture Map
│   ├── decisions/             #   Architecture Decision Records (ADRs)
│   ├── patterns/              #   Implementation patterns
│   └── reference/             #   Templates & references
├── tests/                     # Unit + integration test suites
├── scripts/                   # Quality checks, linters, migrations, dev CLIs
├── main.py                    # Application entry point
├── pyproject.toml             # uv dependencies & tool config
└── CLAUDE.md                  # AI / developer quick-reference guide
```

---

## Core Principles

### 1. Knowledge-First Design
All operations begin with knowledge discovery or application. Tasks emerge from understanding, not arbitrary lists.

### 2. One Path Forward
Single, clear way to accomplish each task. No backward compatibility burden. Replaced code is deleted — never archived, never maintained.

### 3. Protocol-Based Dependency Injection
All services use Python Protocol interfaces for maximum flexibility and testability.

### 4. One Model, One Reader
- **Pydantic** at system boundaries (HTTP, files)
- **Frozen dataclasses** for domain models (immutable core), one per stored thing
- **The Neo4j mapper** reads and writes them, the one path between a model and a node

### 5. Fail-Fast Philosophy
Neo4j must be reachable, and every credential the active intelligence tier needs must be set — the system fails loud and clear at boot otherwise. Boot checks that an AI provider's credential is present, not that the provider answers: an outage surfaces at first use. AI credentials are required only at `INTELLIGENCE_TIER=full`: OpenAI always, Deepgram unless `TRANSCRIPTION_ENABLED=false` turns transcription off; `INTELLIGENCE_TIER=core` runs the complete Analog layer (graph, CRUD, ingestion, keyword search, analytics) without them.

### 6. LifePath Destination
Everything flows toward your ultimate life vision. Every task, habit, and goal aligns with where you're going.

### 7. Analog-to-Digital Development
Development mirrors analog note-taking: think deeply, plan on paper, then implement in code. See `CLAUDE.md` for details.

---

## Development

### Running Tests

**Integration Tests**
```bash
uv run pytest tests/integration/
```

**Unit Tests**
```bash
uv run pytest tests/unit/
```

**All Tests**
```bash
uv run pytest
```

### Code Quality

**Type Checking**
```bash
uv run mypy core/
uv run pyright core/
```

**Linting**
```bash
uv run ruff check .
uv run ruff format .
```

### Development Workflow

1. **Read documentation first**: Check `/docs/` for patterns and ADRs
2. **Follow file naming**: File names must reflect function (no random/whimsical names)
3. **Use local docs**: Curated docs in `/docs/` before external sources
4. **Write tests**: Integration tests required for all new features
5. **Document decisions**: Create ADR for significant architectural choices

---

## Documentation

### Primary Documentation: `/docs/`

- **[Core Architecture Map](docs/architecture/CORE_ARCHITECTURE_MAP.md)** - Plain-English map of the 5 core pillars and Secondary/Later systems
- **[Start Here](docs/START_HERE.md)** - 5-minute developer onboarding
- **[Entity Type Architecture](docs/architecture/ENTITY_TYPE_ARCHITECTURE.md)** - All 25 EntityTypes and behavioral traits
- **[Architecture Decision Records (ADRs)](docs/decisions/)** - Documented architectural decisions
- **[CLAUDE.md](CLAUDE.md)** - Quick reference for AI assistants and developers
- **[TESTING.md](TESTING.md)** - Test strategy and patterns

### Key ADRs

| ADR | Topic | Category |
|-----|-------|----------|
| 001 | Unified User Context Single Query | Query Architecture |
| 013 | KU UID Flat Identity | Pattern/Practice |
| 014 | Unified Content Ingestion | Pattern/Practice |
| 015 | MEGA-QUERY Rich Queries Completion | Query Architecture |
| 016 | Context Builder Decomposition | Pattern/Practice |
| 018 | User Roles Four-Tier System | Pattern/Practice |
| 020 | FastHTML Route Registration Pattern | Pattern/Practice |

**See**: `/docs/decisions/` for all ADRs

### Documentation Hierarchy

1. **`/docs/`** - Single source of truth (in-project)
2. **`CLAUDE.md`** - Quick reference with pointers to detailed docs

---

## Contributing

### Before You Start

1. **Read the philosophy**: Understand the analog-to-digital model in `CLAUDE.md`
2. **Check existing patterns**: Review `/docs/patterns/` for established conventions
3. **Review ADRs**: See what architectural decisions have already been made

### Development Guidelines

1. **File Naming Convention**: Files must have descriptive names reflecting their purpose
2. **No Archive Files**: Delete old code completely - no `.backup`, `.old`, or `archive/` directories
3. **Error Handling**: Use `Result[T]` pattern - all service methods return `Result`
4. **Async Consistency**: All database operations must be async
5. **Type Safety**: Use MyPy/Pyright - types are required, not optional
6. **Documentation**: Update both `CLAUDE.md` summary AND detailed docs in `/docs/`

### Creating New Features

1. **Plan First**: For non-trivial features, create an ADR first
2. **Follow Factory Pattern**: Routes use factory pattern (see existing domains)
3. **Protocol-Based**: Define Protocol interface before implementation
4. **Write Integration Tests**: 100% of new features need integration tests
5. **Update Documentation**: Add to relevant `/docs/` files

### Code Style

- **Imports**: Use `from core.utils.result_simplified import Result`
- **Error Pattern**: Use `.is_error` (not `.is_err`)
- **Logging**: Use structured logging (not `print()`)
- **Async**: Prefix async functions with `async def`
- **Types**: Use Python 3.12+ type parameter syntax

---

## Technology Stack

### Core Technologies

- **Language**: Python 3.15
- **Web Framework**: FastHTML
- **Database**: Neo4j, calendar line — exact pin lives only in `../infrastructure/docker-compose.yml` (ADR-067 § 3a)
- **Package Manager**: uv
- **Type Checking**: MyPy + Pyright
- **Testing**: pytest

### Key Libraries

- **Pydantic** - Data validation and settings
- **structlog** - Structured logging
- **result_simplified** - Custom `Result[T]` type for error handling (`core/utils/result_simplified.py`)
- **OpenAI** / **Anthropic** - LLM + embedding provider SDKs, used directly behind
  `ChatCompletionPort` / `EmbeddingClientOperations` (ADR-063) — no orchestration framework
- **uvicorn** - ASGI server

### Frontend

- **FastHTML** - Server-rendered Python HTML components (`ui/`)
- **HTMX** - Server-driven partial updates and form interactions
- **Alpine.js** - Lightweight client UI state (modals, toggles, filters)
- **Tailwind CSS** + **Lucide icons** - Styling and iconography

---

## Status

- **Architecture:** 5 core pillars backed by 25 EntityTypes + Neo4j graph persistence (see [`CORE_ARCHITECTURE_MAP.md`](docs/architecture/CORE_ARCHITECTURE_MAP.md))
- **Quality & Tests:** `./dev quality` (Ruff, MyPy, SKUEL linter, route/Cypher audits) + unit and Neo4j integration suites (see [TESTING.md](TESTING.md))
- **Documentation:** Curated architecture guides, patterns, and ADRs in [`docs/`](docs/INDEX.md)

---

## Demo & Examples

### Mindfulness 101 Demo

Try SKUEL with a complete curriculum bundle. **Prerequisite:** the bundle is authored in the
content vault, an Obsidian vault *outside this repository* — `INGESTION_PATH` (default
`/home/mike/0bsidian/0vault/`) must point at a vault holding `Lp/lp_mindfulness-101.md` and its
`Ps/Ps_dev/mindfulness-101*` path steps. A clean clone has no such vault; confirm before
touching the database:

```bash
# 1. Confirm the vault holds the whole bundle (INGESTION_PATH, or the default vault) — stop here if any file is missing
V="${INGESTION_PATH:-/home/mike/0bsidian/0vault}"
ls "$V"/Lp/lp_mindfulness-101.md "$V"/Ps/Ps_dev/mindfulness-101_Ps.md \
   "$V"/Ps/Ps_dev/mindfulness-101_step-1_Ps.md "$V"/Ps/Ps_dev/mindfulness-101_step-2_Ps.md \
   "$V"/Exer/mindfulness-starter_exer.md

# 2. Pin this shell explicitly to your disposable local sandbox (never live AuraDB),
#    verify it answers, and stop here if verification fails
export SKUEL_CREDENTIAL_BACKEND=env
export NEO4J_URI=neo4j://127.0.0.1:7687
export NEO4J_USERNAME=neo4j
export NEO4J_PASSWORD="<sandbox-password>"   # matches NEO4J_AUTH
./dev neo4j-identity || exit 1

# 3. Complete database reset (confirm the printed URI matches your local sandbox)
uv run python scripts/clear_neo4j.py reset
# Type: DELETE EVERYTHING

# 4. Ingest the content vault into the same sandbox
./dev vault-sync --vault content

# 5. Explore in Neo4j Browser
# Open: http://localhost:7474
```

The Mindfulness 101 bundle in the content vault (a learning path, its path steps and an exercise) is the smallest end-to-end curriculum to explore SKUEL's knowledge-centric approach.

**For complete demo documentation**, see `/docs/examples/mindfulness-101-demo.md`

---

## Getting Help

### Documentation Resources

1. **Core mental model**: Start with [`CORE_ARCHITECTURE_MAP.md`](docs/architecture/CORE_ARCHITECTURE_MAP.md)
2. **Quick reference**: Check [`CLAUDE.md`](CLAUDE.md)
3. **Architecture decisions**: Review ADRs in [`docs/decisions/`](docs/decisions/)
4. **Implementation patterns**: See [`docs/patterns/`](docs/patterns/)
5. **All 25 EntityTypes**: Read [`docs/architecture/ENTITY_TYPE_ARCHITECTURE.md`](docs/architecture/ENTITY_TYPE_ARCHITECTURE.md)

### External Library Docs

Always check local docs first:
- **FastHTML**: [`docs/llms.txt/fasthtml-llms.txt`](docs/llms.txt/fasthtml-llms.txt) (10K+ lines)
- **Neo4j**: [`docs/patterns/query_architecture.md`](docs/patterns/query_architecture.md), [`docs/patterns/NEO4J_SERVER_TUNING.md`](docs/patterns/NEO4J_SERVER_TUNING.md)
- **Pydantic**: [`docs/patterns/API_VALIDATION_PATTERNS.md`](docs/patterns/API_VALIDATION_PATTERNS.md)

---

## License

[MIT](../LICENSE)

---

## Project Scope

**Important**: This directory contains SKUEL application code. Local Neo4j sandbox configuration lives in `../infrastructure/`.
