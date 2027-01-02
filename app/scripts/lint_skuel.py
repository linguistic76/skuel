#!/usr/bin/env python3
"""
SKUEL Unified Linter
====================

Single linter enforcing all SKUEL architectural and code patterns.

RULES (by severity):

CRITICAL (blocks CI):
  SKUEL001: No APOC path procedures above the boundary (core/, routes, ui/)

ERROR (blocks CI):
  SKUEL002: Semantic type enums (not magic strings)
  SKUEL003: .is_err deprecated - use .is_error
  SKUEL020: FastHTML @rt handlers must annotate `request: Request` (not Any)
  SKUEL021: No raw Cypher above the boundary — core/, routes, ui/ (ADR-044)
  SKUEL022: core/ must not import adapters/ (dependency direction, ADR-044)
  SKUEL023: core/ must type backend against a core/ports protocol — not a concrete
            adapter class, and not Any / bare-unannotated, whether the class assigns
            self.backend, only declares it, or merely inherits it from a
            Base*[Any, ...] parameterisation (ADR-044)
  SKUEL024: No cls= / **kwargs collision in FT helpers (latent TypeError crash)
  SKUEL025: No deleted Activity *UpdatePayload — use the frozen *UpdateIntent (ADR-066)
  SKUEL027: ui/ must not import adapters/ at runtime (ui renders; routes compose)
  SKUEL032: core/ must not import ui/ at runtime (ADR-058; SKUEL022's ui/ twin)
  SKUEL034: No substring test against a uid — entity kind comes from label /
            entity_type / edge, never from UID spelling (ADR-013 never-sniff)
  SKUEL035: adapters/inbound/ imports Request from adapters.inbound.fasthtml_types —
            the one boundary spelling, not fasthtml.common / starlette.requests
  SKUEL036: A role-gated handler never calls require_authenticated_user — the
            decorator authenticated and fetched the caller; read current_user.uid
  SKUEL037: Errors.not_found takes a resource NAME — not an f-string, a call, a
            concatenation or a sentence; the diagnosis goes in reason=
  SKUEL038: No uncalled datetime.now / date.today (default_factory=date.today) — the
            process-clock read ruff's DTZ, which sees only calls, does not see

WARNING (blocks `./dev lint` / `./dev quality` via --strict; plain runs report only):
  SKUEL005: Result[T] return types on service methods
  SKUEL007: String-based Result.fail() - use Errors factory
  SKUEL008: No wrapper classes around UniversalNeo4jBackend
  SKUEL011: hasattr() in production code - use Protocol/isinstance
  SKUEL012: Lambda expressions - use named functions
  SKUEL013: RelationshipName enum usage (not magic strings)
  SKUEL014: EntityType/NonEntityDomain enum usage (not magic strings)
  SKUEL015: print() in production code - use logger instead
  SKUEL016: Stale Poetry references - SKUEL uses uv
  SKUEL017: Bare except Exception - use specific exception types
  SKUEL018: Direct access to RichUserContext RICH_ONLY_FIELDS - use accessors
  SKUEL019: Credential-shaped env reads bypassing get_credential()
  SKUEL026: Suppression comment that suppresses nothing (rot / typo / unsupported rule)
  SKUEL028: Result.fail(result.expect_error()) - use Result.fail(result) to propagate
  SKUEL030: Unregistered relationship type / node label in persistence Cypher
  SKUEL031: Stale pip references - SKUEL uses uv
  SKUEL033: Above-boundary docstring opens with, or hosts, Cypher — intent, not mechanism
            (SERVICE_DOCSTRING_STYLE.md § Where this applies)

INFO (informational, visibility only):
  SKUEL006: TODO/FIXME comments - track technical debt

OPT-IN AUDIT (excluded from default sweeps; run via --rule):
  SKUEL029: async def without await - sync body declared async
            (~205 sites as of 2026-07; opt-in until that debt shrinks, then promote)

AUTO-FIXABLE:
  SKUEL003: .is_err → .is_error
  SKUEL009: Single-element tuple defaults (int = (0,) → int = 0)
  SKUEL010: Nested empty tuple defaults (((),) → ())

Usage:
    uv run python scripts/lint_skuel.py              # Report violations (with code context)
    uv run python scripts/lint_skuel.py --fix        # Auto-fix where possible
    uv run python scripts/lint_skuel.py --strict     # Treat warnings as errors
    uv run python scripts/lint_skuel.py --changed    # Lint only files changed vs main branch
    uv run python scripts/lint_skuel.py --staged     # Lint only staged files (pre-commit)
    uv run python scripts/lint_skuel.py --file core/services/  # Lint specific path
    uv run python scripts/lint_skuel.py --rule SKUEL003  # Run specific rule only
    uv run python scripts/lint_skuel.py --explain SKUEL003  # Show rule documentation
    uv run python scripts/lint_skuel.py --quiet      # Minimal output for CI
    uv run python scripts/lint_skuel.py --no-context  # Hide code context

Last Updated: April 2026
"""

import ast
import io
import itertools
import os
import re
import string
import subprocess
import sys
import time
import tokenize
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from operator import itemgetter
from pathlib import Path
from typing import ClassVar, TypeVar, cast

from core.utils.terminal_colors import Colors

# Shared with cypher_linter.py (CYP011) — one registry reader, one name scanner.
sys.path.insert(0, str(Path(__file__).parent))
from cypher_vocabulary import (  # type: ignore[import-not-found]
    INTERPOLATION_SENTINEL,
    Vocabulary,
    bare_alternation_parts,
    fstring_part_ids,
    leading_cypher_clause,
    load_vocabulary,
    render_fstring,
    scanning_fragment_at,
    unregistered_edge_names,
    unregistered_names,
)

# Shared with audit_raw_headers.py — one exclusion vocabulary, one walk helper.
from quality_discovery import is_excluded, walk_python_files  # type: ignore[import-not-found]


class Severity(Enum):
    """Violation severity levels."""

    CRITICAL = "CRITICAL"  # Blocks CI, must fix
    ERROR = "ERROR"  # Blocks CI, must fix
    WARNING = "WARNING"  # Reported, doesn't block
    INFO = "INFO"  # Informational only


# Rule documentation for --explain
RULE_DOCS: dict[str, dict[str, str]] = {
    "SKUEL001": {
        "title": "No APOC Above the Hexagonal Boundary",
        "severity": "CRITICAL",
        "description": """APOC is banned everywhere above the ADR-044 boundary:
core/, any /services/ path, and the inbound/presentation layers (adapters/inbound/, ui/).
The fix is not "swap APOC for hand-written Cypher" — code above the boundary may not
author Cypher at all (SKUEL021), nor import adapters (SKUEL022). Move the query onto the
domain backend and call a named backend method from the service. The backend composes its
Cypher from the pure-Cypher build_* functions in adapters/persistence/neo4j/query/cypher/.

APOC is only allowed in adapter layer (adapters/persistence/*) for complex traversals.
Shares SKUEL021's gate — a CALL apoc... is Cypher, so the layers that may not author
Cypher may not author APOC either.

Matches the `apoc.` NAMESPACE, not a curated procedure list: apoc.convert.*,
apoc.coll.*, apoc.text.*, apoc.periodic.* and every future APOC addition are covered
without maintenance. apoc.meta.* is NOT an exception — that allowance is the Neo4j
server plugin allowlist (dbms_security_procedures_allowlist), exercised only by
tests/integration/test_apoc_canary.py, which this rule skips as a test file.""",
        "good": """# In a service: call the named method — no Cypher, no APOC, no execute_query().
# RelationshipOperationsMixin.get_prerequisites delegates to
# self.backend.prerequisite_traversal(), which composes pure Cypher below the
# boundary from the build_* functions in adapters/persistence/neo4j/query/cypher/.
prereqs = await self.get_prerequisites(uid, depth=3)

# No mixin method for your query yet? Add one to the DOMAIN BACKEND and call that —
# never inline Cypher in the service:
#     rows = await self.backend.prerequisite_traversal(uid, rel_types, depth=3)""",
        "bad": """# Don't use APOC above the boundary
query = "CALL apoc.path.subgraphAll(n, {...})"
result = await backend.execute_query(query)""",
    },
    "SKUEL002": {
        "title": "Use SemanticRelationshipType Enum",
        "severity": "ERROR",
        "description": """Use SemanticRelationshipType enum instead of magic strings
for semantic relationship types. This ensures type safety and autocomplete.""",
        "good": """from core.models.enums import SemanticRelationshipType
rel_type = SemanticRelationshipType.REQUIRES_THEORETICAL_UNDERSTANDING""",
        "bad": """# Magic string - error prone
rel_type = "REQUIRES_THEORETICAL_UNDERSTANDING" """,
    },
    "SKUEL003": {
        "title": "Use .is_error Instead of .is_err",
        "severity": "ERROR",
        "description": """The .is_err property is deprecated. Use .is_error for better
readability and consistency with .is_ok/.is_error naming.""",
        "good": """if result.is_error:
    return result""",
        "bad": """if result.is_err:  # Deprecated
    return result""",
        "autofix": "Automatically replaced by --fix",
    },
    "SKUEL005": {
        "title": "Service Methods Should Return Result[T]",
        "severity": "WARNING",
        "description": """Public async service methods should return Result[T] for
consistent error handling throughout the application.

Suppress: # skuel-lint: disable=SKUEL005 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL005 -- <reason>""",
        "good": """async def get_task(self, uid: str) -> Result[Task]:
    ...""",
        "bad": """async def get_task(self, uid: str) -> Task:  # Should be Result[Task]
    ...""",
    },
    "SKUEL006": {
        "title": "TODO/FIXME Comments",
        "severity": "INFO",
        "description": """Tracks TODO and FIXME comments for technical debt visibility.
Categorized TODOs use parenthetical tags to indicate blocker type:

- TODO(blocked:<reason>): Waiting on external dependency (graph-data, embeddings, test-infra)
- TODO(deferred): Deliberately postponed feature work
- TODO(implementable): Ready to implement, no blockers

Uncategorized TODOs should be tagged with one of the above categories.""",
        "good": """# TODO(blocked:graph-data): Needs alignment snapshot nodes in Neo4j
# TODO(deferred): Record context-aware completion data""",
        "bad": """# TODO: Implement this feature later
# FIXME: This needs to be refactored""",
    },
    "SKUEL007": {
        "title": "Use Errors Factory for Result.fail()",
        "severity": "WARNING",
        "description": """Use the Errors factory (Errors.validation(), Errors.not_found(), etc.)
instead of string-based Result.fail() for structured error handling. Catches both
string literals and str(...) wraps; propagate existing failures with
Result.fail(result), not Result.fail(str(result.error)).

Scope: core/services/ plus the inbound/presentation layers (adapters/inbound/,
ui/, api/).""",
        "good": """return Result.fail(Errors.not_found("Task", uid))
return Result.fail(Errors.validation("Invalid input", field="email"))
return Result.fail(result)  # Error propagation""",
        "bad": """return Result.fail("Task not found")  # String-based
return Result.fail(f"Error: {e}")  # String-based
return Result.fail(str(result.error))  # str() wrap - use Result.fail(result)""",
    },
    "SKUEL008": {
        "title": "No Wrapper Classes Around UniversalNeo4jBackend",
        "severity": "WARNING",
        "description": """Use UniversalNeo4jBackend directly instead of creating wrapper classes.
Domain backends in adapters/persistence/neo4j/backends/ are legitimate extensions with
domain-specific relationship Cypher. New wrapper classes outside backends/ are violations.""",
        "good": """tasks_backend = UniversalNeo4jBackend[Task](driver, "Task", Task)
# Domain backends in backends/ are legitimate (TasksBackend, PsBackend, etc.)""",
        "bad": """class TasksBackend(UniversalNeo4jBackend[Task]):  # Don't create outside backends/
    pass""",
    },
    "SKUEL009": {
        "title": "Single-Element Tuple Defaults Are Bugs",
        "severity": "WARNING",
        "description": """A single-element tuple like (0,) is usually a mistake. If you want
a scalar default, remove the parentheses and comma.""",
        "good": """count: int = 0
name: str = "" """,
        "bad": """count: int = (0,)  # Probably meant 0
name: str = ("",)  # Probably meant "" """,
        "autofix": "Automatically replaced by --fix",
    },
    "SKUEL010": {
        "title": "Nested Empty Tuples Can't Be Stored",
        "severity": "WARNING",
        "description": """Neo4j cannot store nested collections. Use () instead of ((),).""",
        "good": """items: tuple = ()""",
        "bad": """items: tuple = ((),)  # Neo4j can't store this""",
        "autofix": "Automatically replaced by --fix",
    },
    "SKUEL011": {
        "title": "No hasattr() in Production Code",
        "severity": "WARNING",
        "description": """Use explicit type checks (isinstance, Protocol) instead of hasattr().
hasattr() is error-prone and bypasses type safety.

Exceptions: tests/, sort_functions.py.
Suppress: # skuel-lint: disable=SKUEL011 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL011 -- <reason>""",
        "good": """# Use Protocol checking
if isinstance(obj, HasValue):
    return obj.value

# Use explicit attribute check
if user.preferences is not None:
    prefs = user.preferences

# Use helper for enums
from core.utils.type_converters import get_enum_value
value = get_enum_value(obj)""",
        "bad": """# hasattr bypasses type safety
if hasattr(obj, 'value'):
    return obj.value

if hasattr(user, 'preferences'):
    prefs = user.preferences""",
    },
    "SKUEL012": {
        "title": "No Lambda Expressions",
        "severity": "WARNING",
        "description": """Use named functions instead of lambda expressions. Named functions
are self-documenting, testable, and reusable.

For simple attribute or item extraction use operator.attrgetter / operator.itemgetter —
they are named, stdlib callables that satisfy this rule.
Define a named helper only for domain logic, None-fallback, or composite sort keys.
Do NOT add one-liner wrappers to sort_functions.py for plain field access.

Exceptions: tests/, examples/, scripts/.
Suppress: # skuel-lint: disable=SKUEL012 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL012 -- <reason>""",
        "good": """from operator import attrgetter, itemgetter

tasks.sort(key=attrgetter('due_date'))
results.sort(key=itemgetter(1), reverse=True)

# Only define a named helper when there is real logic:
def get_priority_value(item):
    \"\"\"Convert priority enum/string to numeric, with Neo4j string fallback.\"\"\"
    ...

tasks.sort(key=get_priority_value)""",
        "bad": """tasks.sort(key=lambda t: t.priority.to_numeric())
get_priority = lambda item: item.priority.to_numeric()

# Also bad — one-liner wrappers in sort_functions.py are not the solution:
# def get_due_date(task): return task.due_date  (use attrgetter instead)""",
    },
    "SKUEL013": {
        "title": "Use RelationshipName Enum",
        "severity": "WARNING",
        "description": """Use RelationshipName enum instead of magic strings for
relationship type parameters. Single source of truth in relationship_names.py.
Scope: any /services/ path plus adapters/inbound/, ui/, and api/.

Suppress (boundary-shaped literals, e.g. an external system's status string
that collides with a relationship name):
  # skuel-lint: disable=SKUEL013 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL013 -- <reason>""",
        "good": """from core.models.relationship_names import RelationshipName
await backend.add_relationship(uid1, RelationshipName.SUPPORTS_GOAL, uid2)""",
        "bad": """# Magic string - error prone
await backend.add_relationship(uid1, "SUPPORTS_GOAL", uid2)""",
    },
    "SKUEL014": {
        "title": "Use EntityType/NonEntityDomain Enum",
        "severity": "WARNING",
        "description": """Use EntityType or NonEntityDomain enum instead of magic strings for entity type
identification. Provides type safety and compile-time verification.
Scope: any /services/ path plus adapters/inbound/, ui/, and api/.

Suppress (boundary-shaped comparisons against a local taxonomy whose values
merely collide with entity-type names — form-state protocols, tab ids,
source-kind unions, display labels):
  # skuel-lint: disable=SKUEL014 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL014 -- <reason>""",
        "good": """from core.models.enums.entity_enums import EntityType
if entity.entity_type == EntityType.TASK:
    ...
if EntityType.TASK in activity.contexts:
    ...""",
        "bad": """# String comparison - error prone
if entity_type == "task":
    ...
if "task" in contexts:
    ...""",
    },
    "SKUEL015": {
        "title": "No print() in Production Code",
        "severity": "WARNING",
        "description": """Use logger.*() instead of print() for production runtime output.
Print bypasses logging infrastructure, making debugging and monitoring harder.

Exceptions: scripts/, debug utilities, docstring examples, __main__ blocks.
Suppress: # skuel-lint: disable=SKUEL015 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL015 -- <reason>""",
        "good": """from core.utils.logging import get_logger
logger = get_logger("skuel.config")

def validate_config():
    if missing:
        logger.error("Missing config", missing=missing)
        return False""",
        "bad": """def validate_config():
    if missing:
        print(f"Missing: {missing}")  # Bypasses logging
        return False""",
    },
    "SKUEL016": {
        "title": "No Stale Poetry References",
        "severity": "WARNING",
        "description": """SKUEL migrated from Poetry to uv. References to poetry commands,
poetry.lock, or [tool.poetry] sections should be updated to their uv equivalents.

Common replacements:
  poetry install → uv sync
  poetry add → uv add
  poetry run → uv run
  poetry.lock → uv.lock
  [tool.poetry] → [project]

Line-based, so comments and docstrings are in scope on purpose: a docstring that
still says `poetry install` is a stale instruction. Naming the pattern in order to
ban it is what the suppression is for.
Suppress: # skuel-lint: disable=SKUEL016 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL016 -- <reason>""",
        "good": """# Install dependencies
uv sync

# Add a package
uv add weasyprint

# Run a script
uv run python scripts/my_script.py""",
        "bad": """# Stale Poetry references
poetry install
poetry add weasyprint
poetry run python scripts/my_script.py""",
    },
    "SKUEL017": {
        "title": "Narrow except Exception Catches",
        "severity": "WARNING",
        "description": """Bare `except Exception` catches mask bugs and make debugging harder.
Use specific exception types from core.utils.exception_types instead.

Allowed markers that suppress this rule:
  # intentional-broad: <reason>  — for catches that must remain broad (event handlers, monadic boundaries)
  # safety-net: <reason>         — for temporary broad catches during narrowing rollout

Import exception tuples from core.utils.exception_types:
  NEO4J_EXCEPTIONS, LLM_EXCEPTIONS, OPENAI_EXCEPTIONS, ANTHROPIC_EXCEPTIONS,
  FILE_IO_EXCEPTIONS, PARSING_EXCEPTIONS, DATA_CONVERSION_EXCEPTIONS, CONFIG_EXCEPTIONS""",
        "good": """from core.utils.exception_types import NEO4J_EXCEPTIONS
try:
    result = await self.backend.get(uid)
except NEO4J_EXCEPTIONS as e:
    return Result.fail(Errors.database(operation="get", message=str(e)))""",
        "bad": """try:
    result = await self.backend.get(uid)
except Exception as e:  # Too broad — masks non-database bugs
    return Result.fail(Errors.database(operation="get", message=str(e)))""",
    },
    "SKUEL018": {
        "title": "No Direct Access to RichUserContext RICH_ONLY_FIELDS",
        "severity": "WARNING",
        "description": """RichUserContext.RICH_ONLY_FIELDS default to None at standard depth and
are populated only by build_rich(). Direct attribute reads silently leak None
into call sites and defeat the accessor contract.

Use accessors from UserContext:
  Strict (raises at standard depth):   get_X() / get_tasks_by_goal() / get_blocked_tasks()
  Graceful (empty fallback):           X_or_empty() / tasks_by_goal_or_empty() /
                                       blocked_task_uids_or_empty()

Rich-only fields:
  tasks_by_goal, habits_by_goal, at_risk_habits, blocked_task_uids,
  principle_guided_choice_counts, principle_choice_satisfaction_avg,
  recent_principle_aligned_choices, principle_integration_score

Relationship to RichUserContext (design note):
  RichUserContext narrows these fields to non-None at the type level. That
  guard is about static None-safety, not about bypassing this rule. This
  check is intentionally name-based (not type-aware) so every consumer uses
  the same read path — accessors — regardless of whether its local context
  is typed as UserContext or RichUserContext. The two mechanisms stack:
  narrow the type for compile-time safety, call the accessor at the read site.

Whitelisted files (direct access allowed):
  core/services/user/unified_user_context.py   — accessor definitions
  core/services/user/user_context_populator.py — rich-build writes
  tests/**                                     — fixtures and assertions
  (RichUserContext-typed consumers are NOT whitelisted — they still go
  through accessors.)""",
        "good": """# Strict: crash if not rich (intelligence services)
habits = self.context.get_habits_by_goal()

# Graceful: empty fallback (UI, stats)
at_risk = context.at_risk_habits_or_empty()
if at_risk := context.at_risk_habits_or_empty():
    ...""",
        "bad": """# Silent None leak at standard depth
if user_context.at_risk_habits:
    ...

# Asserts only fire in debug builds
assert self.context.habits_by_goal is not None
for goal_uid in self.context.habits_by_goal:
    ...""",
    },
    "SKUEL019": {
        "title": "Credential Reads Must Go Through get_credential()",
        "severity": "ERROR / WARNING",
        "description": """Credential-shaped env reads (`os.getenv`, `os.environ.get`,
`os.environ[K]`) must route through `get_credential()` from
`core.config.credential_store`. The funnel dispatches to the active backend
(`SKUEL_CREDENTIAL_BACKEND=keyring` → OS keychain, `env` → the process
environment) and falls back to env when the backend has no value. Raw
`os.getenv` reads silently skip the keychain on a desktop and only happen to
work if the user runs through the `with-secrets` wrapper — fragile and
inconsistent.

Severity is decided by name:
  ERROR    — Name matches the credential catalog mirrored from
             `core/config/credential_store.py::CREDENTIAL_CATALOG`
             (e.g. NEO4J_PASSWORD, OPENAI_API_KEY, RESEND_API_KEY).
  WARNING  — Name matches the credential-shape regex (`*_PASSWORD`, `*_TOKEN`,
             `*_API_KEY`, `*_SECRET`, `*_AUTH`, `*_PAT_*`) but isn't yet in
             the catalog — likely a new credential that should be added.

Exempt files (raw env reads are the implementation):
  core/config/credential_store.py        — defines get_credential()
  core/config/credential_setup.py        — reads the migration source
  scripts/migrate_secrets_to_keychain.py — keychain migration source
  Test files                             — fixtures often poke env directly

Suppress: # skuel-lint: disable=SKUEL019 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL019 -- <reason>""",
        "good": """from core.config.credential_store import get_credential

api_key = get_credential("OPENAI_API_KEY", fallback_to_env=True)
if not api_key:
    raise RuntimeError("OPENAI_API_KEY missing — set via `uv run python -m core.config`")""",
        "bad": """import os

api_key = os.environ.get("OPENAI_API_KEY")              # ERROR — in catalog
hf_token = os.getenv("HF_API_TOKEN")                    # ERROR — in catalog
neo4j_auth = os.environ["NEO4J_AUTH"]                   # WARNING — matches *_AUTH regex
stripe = os.getenv("CUSTOM_INTEGRATION_TOKEN")          # WARNING — matches *_TOKEN regex""",
    },
    "SKUEL020": {
        "title": "FastHTML Route Handlers Must Annotate request: Request",
        "severity": "ERROR",
        "description": """A FastHTML route handler (decorated with @rt(...), @app.get/post/
put/delete/patch/route(...)) whose parameter named `request` is annotated as anything
other than `Request` (e.g. `request: Any`) is silently broken.

FastHTML resolves handler annotations at runtime and instantiates the annotated class
(anno(**cargs)). Annotated `request: Any`, it treats `request` as a REQUIRED input field
to extract from the query/body and returns 400 "Missing required field: request" for every
caller — BEFORE any wrapping decorator runs. @boundary_handler, @csrf_protected, and
@require_* all use @wraps, so they preserve the broken inner annotation and the 400 fires
through them. The route fails closed (no data leak) but is dead, and its auth/CSRF gate
never executes.

This is invisible to mypy/ruff/the Route Security Audit — only a live request surfaces it.

Fix: annotate `request: Request` and add a RUNTIME import
`from adapters.inbound.fasthtml_types import Request` (not TYPE_CHECKING-only — files with
`from __future__ import annotations` still need the name resolvable at runtime). Unannotated
`request` is fine — FastHTML injects it. Helpers/middleware that are not @rt-decorated are
never bound by FastHTML and are not flagged.

Suppress: # skuel-lint: disable=SKUEL020 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL020 -- <reason>""",
        "good": """from adapters.inbound.fasthtml_types import Request

@rt("/manifest.json")
async def pwa_manifest(request: Request) -> FileResponse:
    ...""",
        "bad": """@rt("/manifest.json")
async def pwa_manifest(request: Any) -> FileResponse:  # 400s before any gate runs
    ...""",
    },
    "SKUEL021": {
        "title": "No Raw Cypher Above the Hexagonal Boundary",
        "severity": "ERROR",
        "description": """ADR-044 places the hexagonal boundary at UniversalNeo4jBackend /
adapters/persistence/neo4j/. All Cypher lives below that boundary; everything above it
orchestrates and calls backend methods — it does not author Cypher. (SKUEL001 only bans
APOC procedures; this rule covers raw Cypher generally, which was previously unguarded.)

Scope: core/, any /services/ path, and the inbound/presentation layers
(adapters/inbound/, ui/). Routes and renderers are above the boundary for exactly the
reason core/ is — a route composes services, it does not talk to the driver. The inbound
half mirrors SKUEL027, the ui/ sibling SKUEL022 grew for the import-direction rule.

The detector uses two anchors so prose/comments are not caught. Either a paren/sigil-anchored
clause anywhere in the literal (MATCH (, MERGE (, OPTIONAL MATCH (, CREATE (, UNWIND $,
CALL db.), or an UPPERCASE clause keyword at the HEAD of the literal followed by an operand
(RETURN, SHOW, PROFILE, EXPLAIN, DELETE, DETACH DELETE, SET, REMOVE, LOAD CSV, CALL, ...).
The head anchor covers statement families that have no paren or sigil to match on — a
`RETURN 1 as ping` health probe is Cypher; "... via ``DETACH DELETE`` on next failure" is prose.
Comment lines and docstrings are skipped.

All three of the head anchor's conditions — head position, UPPERCASE, and the
whitespace+operand requirement — are load-bearing, and the presentation layer is where
that is easiest to see. Measured across adapters/inbound/ + ui/: relax the anchor to be
case-insensitive and it yields ~80 hits, every one of them an English string that merely
opens with a clause word ("Create Invoice", "Delete", "Show All", "Set your goals",
"Remove this relationship?", methods=["DELETE"]) and not one of them Cypher. Keep all
three and it yields zero. TestSKUEL021::test_english_ui_strings_are_not_cypher pins that
corpus so a future relaxation cannot regress it silently.

Fix: relocate the query into an adapter backend (adapters/persistence/neo4j/) behind a
core/ports protocol. See the relationship / ps_engagement / ingestion / query backends for
the pattern. A composition-root liveness probe on a driver the root itself built is the
one shape that is NOT a port candidate — see services_bootstrap/_system_health.py.

Suppress: # skuel-lint: disable=SKUEL021 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL021 -- <reason>""",
        "good": """# Service delegates to the backend (Cypher lives below the boundary)
result = await self.backend.get_pinned_entities(user_uid)""",
        "bad": """# Raw Cypher authored in a core/services file
result = await self.executor.execute(
    query="MATCH (u:User {uid: $uid})-[:PINNED]->(e) RETURN e.uid", ...
)""",
    },
    "SKUEL022": {
        "title": "core/ Must Not Import adapters/",
        "severity": "ERROR",
        "description": """The hexagonal dependency direction is core → adapter, never the
reverse (ADR-044). A module under core/ that imports from adapters/ inverts that
direction: core is meant to define ports (protocols) and receive concrete adapters by
injection at the composition root, not reach down into them.

AST-based: flags `import adapters...` / `from adapters... import ...` at module scope
OR inside a function (a function-local import is the same runtime dependency, just
deferred past module load — and is the dodge a module-level-only check would miss).

TYPE_CHECKING-only imports are EXEMPT: an import under `if TYPE_CHECKING:` never executes,
so it cannot create a runtime core→adapter dependency (you can't smuggle a real runtime
dependency through it — it would NameError at runtime). Typing `self.backend` against a
concrete adapter class under TYPE_CHECKING is a separate, lower-priority purity concern,
not a layering violation.

Fix: depend on a core/ports protocol and receive the concrete adapter by injection;
build the adapter at the composition root (services_bootstrap/, or a factory below the
boundary). See the PsEngagement / ingestion / finance-renderer inversions for the pattern.

Suppress: # skuel-lint: disable=SKUEL022 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL022 -- <reason>""",
        "good": """# core service depends on a port; the adapter is injected at composition
def __init__(self, backend: PsEngagementOperations) -> None:
    self._backend = backend

# TYPE_CHECKING-only adapter import for an annotation is fine (never executes)
if TYPE_CHECKING:
    from adapters.persistence.neo4j.ps_engagement_backend import PsEngagementBackend""",
        "bad": """# Runtime import of an adapter inside a core/ module — wrong direction
from adapters.persistence.neo4j.ps_engagement_backend import PsEngagementBackend

def __init__(self, executor) -> None:
    # ...or hidden inside a function (still a runtime core→adapter dependency):
    from adapters.persistence.neo4j.ps_engagement_backend import PsEngagementBackend
    self._backend = PsEngagementBackend(executor)""",
    },
    "SKUEL023": {
        "title": "Type Against ports, Not Adapter Classes",
        "severity": "ERROR",
        "description": """The hexagonal dependency direction is core → adapter (ADR-044).
SKUEL022 enforces this at the *runtime import* layer (a runtime `import adapters` from
inside core/ is banned). That rule deliberately exempts `if TYPE_CHECKING:` blocks
because they never execute — they cannot create a runtime dependency.

SKUEL023 closes the remaining *static-type direction* gap. Even when an adapter import
is TYPE_CHECKING-only, typing ``self.backend: KuBackend`` against the concrete adapter
class is design-coupling: it locks the service to a specific adapter instead of the
``core/ports`` protocol it should depend on. The protocol is the contract; the adapter
is one implementation of it.

Unconditional in core/: there is no facade allowlist. The shrinking debt register that
once parked KU/PS/LP, then UserService / UserContextBuilder / InsightStore, was emptied
and removed in July 2026 once every site it covered had a satisfiable core/ports
protocol. CLAUDE.md's "Facade IS the contract" governs the route→service boundary — a
facade being concrete to its *callers* never licensed a concrete ``self.backend``.

AST-based, fail-closed: walks both runtime AND TYPE_CHECKING imports of `adapters.*`,
then flags annotations (instance attribute, function parameter, class-body attribute)
that reference one of those imports. Forward references (string annotations) are
parsed. Subscripts (Optional[X], list[X]) recurse. ``Attribute`` chains walk to the
root Name so module-style aliases (`import adapters.x as xb` + `backend: xb.XBackend`)
are caught. Fully-qualified forward-ref strings (`backend: "adapters.x.XBackend"`,
no import) are caught via the same path — the parsed Attribute chain's root Name is
`adapters`, which the check treats as an implicit adapter reference.

**Annotation-strength sub-check (PR2b, 2026-08):** the checks above ask *which*
type an annotation names; this one asks whether it names anything. A ``core/``
class that ASSIGNS ``self.backend`` — or merely DECLARES a class-body
``backend:`` — must type it against a ``core/ports`` protocol. ``Any`` and
bare-unannotated defeat the boundary just as completely as a concrete adapter,
because either way every ``self.backend.<method>()`` call in the class goes
unchecked (the phantom-method class). Resolution order for an assigner:
``self.backend: X = ...`` → class-body ``backend: X`` → the matching ``__init__``
parameter's annotation → unannotated. Forward-ref strings are parsed, so
``"Any | None"`` is caught with bare ``Any``. TypeVars need no exemption
(``backend: B`` / ``backend: Ops`` is not ``Any``).

Declaration-only ``backend: Any`` — the mixin shape, where the host constructs
the object — triggers as of 2026-08 (PR-C). The host owning the object never made
the mixin's own calls checkable. A *dead* declaration (no ``self.backend`` call
anywhere in the class) flags too; there the fix is deleting the line. The trigger
landed only after all 27 such sites were clean, so it went green with zero
suppressions.

**Inherited-generic sub-check (Scope D, 2026-08):** the two checks above both
need the class to write ``backend`` down somewhere. This one catches the class
that writes nothing: it inherits ``backend: B`` from ``BaseService`` /
``BaseAIService`` / ``BaseAnalyticsService`` / ``BaseRelationshipAnalyticsService`` /
``BasePlanningService`` and parameterised that ``B`` as ``Any`` — or left the
base bare, which makes every parameter ``Any``. Five services in ``core/`` were
in this state (23 unchecked calls). ⚠ Annotating the ``__init__`` parameter does
NOT fix it: the attribute's declared type comes from the base and an assignment
never redeclares it, so
``def __init__(self, backend: SomeOps)`` on a bare ``BaseService`` reads as fixed
and checks nothing (four of the five had exactly that shape). A class-body
``backend: SomeOps`` in the subclass *does* narrow, and the trigger stands down
on it — flagging it would be a false positive. Bases are matched through the
import map, only the FIRST type argument is read, and only an *exact* ``Any``
counts: ``BackendOperations[Any]`` is a typed backend whose model parameter is
loose, a different concern. Landed after all five sites were clean — zero
suppressions.

⚠ A **file-level** ``disable-file=SKUEL023`` silences BOTH sub-checks; line-level
suppressions are unaffected.

**Import-site rule (primary):** adapter imports in ``core/`` must be the plain
``from adapters.<...> import <Name>`` form — no aliasing (``as Y``) and no
module-style imports (``import adapters[...]`` with or without alias). Aliasing
adapter imports in ``core/`` has no demonstrated positive purpose (zero uses in
the codebase as of the rule's introduction) and creates bypass classes for the
annotation-level checks. The annotation-level checks remain as defense in depth
for any path the import gate might miss (e.g. fully-qualified forward-ref strings).

Suffix heuristic: only flags names ending in Backend / Executor / Adapter / Repository /
Client / Driver — naturally excludes adapter enums, configs, and pure-data exports
that legitimately cross the boundary as types.

Fix: switch the TYPE_CHECKING import from the concrete adapter to its
``core/ports/*Operations`` protocol; switch the annotation to the protocol name. The
runtime injection at the composition root is unchanged — the adapter still satisfies
the protocol structurally.

Suppress: # skuel-lint: disable=SKUEL023 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL023 -- <reason>""",
        "good": """# Thin service types against the ports protocol
if TYPE_CHECKING:
    from core.ports.sharing_protocols import SharingOperations

class UnifiedSharingService:
    def __init__(self, backend: "SharingOperations") -> None:
        self.backend = backend""",
        "bad": """# Thin service types against the concrete adapter — design coupling
if TYPE_CHECKING:
    from adapters.persistence.neo4j.backends.sharing_backend import SharingBackend

class UnifiedSharingService:
    def __init__(self, backend: "SharingBackend") -> None:
        self.backend = backend""",
    },
    "SKUEL024": {
        "title": "No cls= / **kwargs Collision in FT Helpers",
        "severity": "ERROR",
        "description": """A helper that hardcodes a ``cls=`` keyword AND splats ``**kwargs``
into the SAME call, without declaring an explicit ``cls`` parameter to absorb a
caller-supplied one, is a latent crash. The moment any caller passes ``cls=``, that value
lands in ``**kwargs`` and collides with the hardcoded keyword:
``TypeError: <fn>() got multiple values for keyword argument 'cls'``.

This bit production: ``SmallText("Recommended Actions:", cls="font-semibold mb-1")`` 500'd
the /insights page (PR #154), and an AST sweep found five more sites (#156/#157). It is
invisible to mypy and ruff — only a caller that actually passes ``cls=`` triggers it, so a
helper can ship the landmine and sit dormant until the first styling override.

AST-based, scope-resolution: for each call passing both a ``cls=`` keyword and a ``**Name``
splat, resolve ``Name`` to the nearest enclosing function scope that binds it, and flag iff
``Name`` is that scope's ``**kwargs`` parameter and the scope has no keyword-passable ``cls``
param (a positional-only ``cls`` does not count). Resolution is STRUCTURAL (compile-time
scope binding), so closures (a nested ``def``/``lambda`` splatting the outer ``**kwargs``)
and rebinds (an inner factory with its own ``cls`` or a local ``kwargs = {}``) are handled
soundly. There is no ``kwargs.pop("cls")`` / reassignment exemption — proving a pop or a
conditional/post-splat reassign sanitizes every path needs control-flow domination, and the
explicit ``cls: str = ""`` parameter is the contract anyway, so such helpers are flagged.

Documented boundary — the rule resolves a NAME's scope but does not track a local
variable's VALUE, so value-flow / alias / taint cases are not chased: ``attrs = kwargs;
Div(.., **attrs)`` and copies/merges (``dict(kwargs)``, ``{**kwargs}``, ``kwargs | extra``).
Sound detection there needs control-flow analysis (the same reason there is no pop/reassign
exemption), these forms do not occur in real helpers, and the explicit parameter removes the
whole class regardless. Adopt the explicit parameter, or suppress with a reason.

Fix: add ``cls: str = ""`` and merge it into the base classes
(``cls=f"...base... {cls}".strip()``). See ui/text.py / ui/patterns/ for the pattern, and
tests/unit/ui/test_cls_merge_contract.py for the contract guard.

Suppress: # skuel-lint: disable=SKUEL024 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL024 -- <reason>""",
        "good": """# Explicit cls param merged into the base classes — no collision
def SmallText(text: str, cls: str = "", **kwargs: Any) -> Span:
    return Span(text, cls=f"text-sm {cls}".strip(), **kwargs)""",
        "bad": """# Hardcoded cls= AND **kwargs, no cls param — caller cls= raises TypeError
def SmallText(text: str, **kwargs: Any) -> Span:
    return Span(text, cls="text-sm", **kwargs)  # SmallText("x", cls="y") -> crash""",
    },
    "SKUEL025": {
        "title": "No Deleted Activity *UpdatePayload (ADR-066)",
        "severity": "ERROR",
        "description": """ADR-066 (Phase 7a) replaced the six Activity Domain ``*UpdatePayload``
TypedDicts with frozen ``*UpdateIntent`` dataclasses and a CRUD base parameterized over the
update type ``U``. The old names — ``TaskUpdatePayload``, ``GoalUpdatePayload``,
``HabitUpdatePayload``, ``EventUpdatePayload``, ``ChoiceUpdatePayload``,
``PrincipleUpdatePayload`` — are deleted. Referencing one rebuilds the abandoned dict
write-path (One Path Forward).

The match is on those six names exactly, not on the ``UpdatePayload`` suffix. No other
update-payload TypedDict exists: a service whose update door carries no intent takes a
``RawChanges`` patch through the same base ``U``.

Trivially sound + AST-structural: flags an import alias, a bare ``Name``, or an ``Attribute``
whose identifier is one of the six fixed forbidden names. No flow analysis — a string literal
naming a type is not a ``Name``/``Attribute`` node, so it is never flagged.

Fix: use the domain ``*UpdateIntent`` (``core/models/<domain>/<domain>_update_intent.py``) or
build it from the request via ``*UpdateRequest.to_intent()``.

Suppress: # skuel-lint: disable=SKUEL025 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL025 -- <reason>""",
        "good": """# Activity update uses the frozen intent
from core.models.task import TaskUpdateIntent
await tasks_service.update_task(uid, TaskUpdateIntent(status="in_progress"))""",
        "bad": """# Resurrects the deleted TypedDict write-path
from core.ports.query_types import TaskUpdatePayload  # SKUEL025
updates: TaskUpdatePayload = {"status": "in_progress"}""",
    },
    "SKUEL026": {
        "title": "Unused Suppression Comment",
        "severity": "WARNING",
        "description": """A ``# skuel-lint: disable[-file]=SKUELXXX`` comment that suppresses
nothing. After the normal scan, the linter re-lints every file containing suppression
comments with suppressions ignored; a comment is USED iff the named rule would fire at
that line (line-level) or anywhere in the file (file-level). Anything else is rot:

- the violation it once guarded was refactored away,
- the named rule does not support inline suppression (only rules that call the
  suppression helpers honor the comment — see SUPPRESSIBLE_RULES),
- the rule ID is unknown / a typo, or
- the comment is malformed (the checkers match the exact substring
  ``# skuel-lint: disable=SKUELXXX`` — e.g. a missing space disables nothing).

Suppressions are exemptions from enforced rules; an inert one silently widens what
readers believe is exempted. Delete it (git history keeps the reason).

Detection is structural: real ``#`` comments are discovered via tokenize, so
suppression examples inside string literals / docstrings are never *counted* as
suppressions. A line-level marker inside a string still silences a substring-matching
rule on its physical line, though, so one that actually silences a rule is flagged
too — move it to a real ``#`` comment (or a file-level comment for a multi-line
docstring). This rule is itself not suppressible.""",
        "good": """route_count = len(app.routes) if hasattr(app, "routes") else 0  # skuel-lint: disable=SKUEL011 -- FastHTML app attribute check
# (SKUEL011 fires on this line without the comment -> the suppression is USED)""",
        "bad": """value = compute()  # skuel-lint: disable=SKUEL011 -- no hasattr here anymore
# (SKUEL011 would not fire on this line -> the comment is rot; delete it)""",
    },
    "SKUEL027": {
        "title": "ui/ Must Not Import adapters/",
        "severity": "ERROR",
        "description": """ui/ is pure presentation — it renders what routes hand it. The
dependency arrows point inward: adapters/inbound (routes) imports ui/ components, never
the reverse at runtime. A runtime `import adapters` inside ui/ inverts that layering.
SKUEL022 enforces the same direction for core/; before this rule existed, no lint watched
ui/, which is how `ui/calendar/converters.py` grew an adapters import (fixed in #653) and
CSRF render helpers were consumed from `adapters/inbound/csrf.py` (split into
`core/utils/csrf_token_context.py` + `ui/patterns/csrf.py` in #654).

AST-based, same mechanics as SKUEL022: flags `import adapters...` /
`from adapters... import ...` at module scope OR inside a function (a function-local
import is the same runtime dependency, deferred past module load — exactly where the
last violations hid: BasePage/navbar's function-local `adapters.inbound.auth` imports,
cleared by the middleware-set auth context in #655).

TYPE_CHECKING-only imports are EXEMPT: an import under `if TYPE_CHECKING:` never
executes, so it cannot create a runtime ui→adapters dependency. Typing a parameter
against `adapters.inbound.fasthtml_types.Request` under TYPE_CHECKING is fine — the
Request protocol lives at the FastHTML boundary by design (CLAUDE.md § FastHTML
boundary).

Fix: move the shared code inward (`core/utils/` or `ui/`) or pass the value in from the
route. For request-derived state, use a middleware-set ContextVar
(`core/utils/auth_context.py`, `core/utils/csrf_token_context.py`) — values flow inward,
ui/ never reaches out.

Suppress: # skuel-lint: disable=SKUEL027 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL027 -- <reason>""",
        "good": """# Route derives state and hands it to the UI; ui/ reads inward-facing context
if TYPE_CHECKING:
    from adapters.inbound.fasthtml_types import Request  # type-only, never executes

from core.utils.auth_context import current_user_role  # middleware-set, flows inward""",
        "bad": """# Runtime adapter import inside a ui/ module — presentation reaching outward
from adapters.inbound.auth import get_session_user

def Navbar(request):
    # ...or hidden inside a function (still a runtime ui→adapters dependency):
    from adapters.inbound.auth import get_session_user
    user = get_session_user(request)""",
    },
    "SKUEL028": {
        "title": "Propagate Errors with Result.fail(result), Not .expect_error()",
        "severity": "ERROR",
        "description": """`Result.fail(result)` is THE propagation path across type boundaries —
it re-wraps the failed result's error without unwrapping it. `.expect_error()` exists to
READ the error (logging, branching on category), not to feed it back into `Result.fail()`:
the round-trip is noise at best, and the sibling shape
`Errors.database(op, str(result.error))` flattens a typed error into a stringly Database
error, losing the original category (the shape #674 cleaned out of ingestion_tracker).

AST-based: flags any `Result.fail(...)` whose argument expression contains an
`.expect_error()` call — including conditional-expression and `str(...)`-wrapped forms.

Suppress: # skuel-lint: disable=SKUEL028 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL028 -- <reason>""",
        "good": """if result.is_error:
    return Result.fail(result)  # propagates the typed error as-is

# Reading the error is what .expect_error() is FOR:
logger.warning(f"lookup failed: {result.expect_error().message}")""",
        "bad": """return Result.fail(result.expect_error())  # pointless unwrap/re-wrap
return Result.fail(
    other.expect_error() if other.is_error else Errors.not_found("Task", uid)
)""",
    },
    "SKUEL029": {
        "title": "async def Without await",
        "severity": "ERROR",
        "description": """CLAUDE.md's async/sync rule: async for I/O, sync for computation —
"if you need await inside the function, make it async def; otherwise use def." An
`async def` whose body never awaits (no `await`, `async for`, `async with`) wraps a
synchronous computation in a coroutine: every caller pays the event-loop round-trip and
the signature lies about the function doing I/O.

PROMOTED 2026-07-18: the reduction arc drove the 215-site baseline (2026-07-17) to 0
(PRs #679-#696), so the rule now runs in every default sweep as an ERROR. Genuine
interface-required async (Protocol/ABC overrides, awaited callbacks, facade delegation,
async context managers) keeps `async def` + an inline suppression.

Trivial bodies are exempt (docstring-only, `pass`, `...`, bare `raise`) — protocol
methods and abstract stubs are declarations, not offenders. Async generators (an own
`yield`) are exempt: `async def` is load-bearing there even without awaits. Awaits inside
NESTED functions don't count for the enclosing def (they belong to the nested one).""",
        "good": """async def fetch_task(self, uid: str) -> Result[Task]:
    return await self.backend.get_by_uid(uid)  # awaits — genuinely async

def score_insights(self, insights: list[Insight]) -> list[Insight]:
    return sorted(insights, key=self._priority)  # pure computation — sync def""",
        "bad": """async def score_insights(self, insights: list[Insight]) -> list[Insight]:
    # no await anywhere — a sync computation wearing an async signature
    return sorted(insights, key=self._priority)""",
    },
    "SKUEL030": {
        "title": "Persistence Cypher Vocabulary Must Be Registered",
        "severity": "WARNING",
        "description": """Every relationship type and node label written in persistence-layer
Cypher must be a registered member of `RelationshipName` / `NeoLabel`. Those enums
document themselves as THE single source of truth ("All valid Neo4j relationship type
names" / "All valid Neo4j node labels in SKUEL"); an edge or label the registry has
never heard of makes that claim false.

The same holds for the `entity_type` discriminator: a quoted value the property is
matched or compared against (`{entity_type: 'exercise'}`, `n.entity_type = 'task'`,
`<>`, `IN [...]`) must be an `EntityType` value.

This is a VOCABULARY rule, not an interpolation-style rule. `[:OWNS]` written as a plain
literal is fine — SKUEL013's `[:{RelationshipName.OWNS}]` interpolation is NOT required
below the boundary. What is checked is only that the NAME exists in the registry.

Why it matters: Neo4j does not validate labels or relationship types, and a property
value is only a string to it. A typo'd `(:KnowlegeDomain)`, `[:OWNS_ENTITY]` or
`{entity_type: 'exercize'}` raises no error — the MATCH simply returns zero rows,
silently, forever. This rule is the only thing standing between a one-character
typo and a feature that quietly returns nothing in production.

Scope: `adapters/persistence/**` (.py string literals + .cypher templates). Docstrings
and other inert bare-string statements are skipped (same model as SKUEL001/SKUEL021), so
illustrative Cypher in prose never trips it. Dynamic names built by interpolation
(`[:HAS_{domain.upper()}]`) are unresolvable statically and are skipped.

`scripts/migrations/*.cypher` are EXCLUDED by design: a migration's whole job is to
reference the old vocabulary it is renaming away, so retired names there are correct.

Suppress (a label/edge genuinely owned by an external or infrastructural schema that the
domain registry should not absorb):
  # skuel-lint: disable=SKUEL030 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL030 -- <reason>""",
        "good": """# Name exists in the registry — literal form is fine below the boundary
query = "MATCH (u:User)-[:OWNS]->(t:Task) RETURN t"

# Interpolated form is equally fine — the rule reads the NAME, not the syntax
query = f"MATCH (u:User)-[:{RelationshipName.OWNS}]->(t:Task) RETURN t\"""",
        "bad": """# 'OWNS_ENTITY' is not a RelationshipName member — silently matches nothing
query = "MATCH (u:User)-[:OWNS_ENTITY]->(t:Task) RETURN t"

# 'Taskk' is a typo — not a NeoLabel member, so the query matches zero rows
query = "MATCH (u:User)-[:OWNS]->(t:Taskk) RETURN t"

# 'exercize' is not an EntityType value — no node stores it
query = "MATCH (e:Entity {entity_type: 'exercize'}) RETURN e\"""",
    },
    "SKUEL031": {
        "title": "No Stale pip References",
        "severity": "WARNING",
        "description": """SKUEL's environments are lockfile-managed by uv end to end (uv sync /
uv add / uv.lock; the production image builds with `uv sync --frozen --no-dev`). A pip
invocation recommended in an error message, docstring, or script installs OUTSIDE the
lock — the resulting environment no longer matches uv.lock, which is the same class of
drift SKUEL016 closed for Poetry.

`uv pip install` is deliberately caught too: uv's pip interface also bypasses uv.lock.

Common replacements:
  pip install <pkg> → uv add <pkg>  (new dependency)
  pip install ...   → uv sync       (restoring a broken/missing environment)
  pip uninstall     → uv remove
  pip freeze        → uv export --format requirements.txt
  python -m pip ... → the uv equivalents above

NOT caught (correct as-is): the pip-audit tool (`pip-audit`, `pip_audit`,
`./dev audit-deps`) — a scanner, not an installer — and read-only `uv pip show/list`
introspection.

Line-based, so comments and docstrings are in scope on purpose: a docstring that
still says `pip install X` is a stale instruction. Naming the pattern in order to
ban it is what the suppression is for.
Suppress: # skuel-lint: disable=SKUEL031 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL031 -- <reason>""",
        "good": """# Restore the locked environment
raise RuntimeError("Neo4j driver not installed. Run: uv sync")

# Add a new dependency
uv add weasyprint""",
        "bad": """# Ad-hoc install outside uv.lock — env no longer matches the lockfile
raise RuntimeError("Neo4j driver not installed. Run: pip install neo4j")

# Same drift through uv's pip interface
uv pip install weasyprint""",
    },
    "SKUEL032": {
        "title": "core/ Must Not Import ui/",
        "severity": "ERROR",
        "description": """SKUEL022's presentation-side twin, and the last unguarded edge of the
ADR-044 hexagon. `core/` computes; `ui/` renders what a route hands it. A runtime
`import ui` inside `core/` inverts that — the domain layer reaching outward to
construct a display type.

ADR-058 § Placement already stated the rule in prose ("putting it in `core/` would
invert the `core → ui` import direction"), and CLAUDE.md repeats it for page contexts —
but nothing enforced it, and the class regrew: `fe3f7a9c2` relocated `core/ui/` to
`ui/` precisely to "remove presentation layer from core domain", yet
`core/services/lp_service.py` still reached back into `ui.ui_types` to CONSTRUCT
`ActivePathData` / `LearningStatsData`, formatting "12h total" and a difficulty label
inside a core service (fixed alongside this rule, #839).

AST-based, same mechanics as SKUEL022/SKUEL027: flags `import ui...` /
`from ui... import ...` at module scope OR inside a function. The function-local case
is the one that matters — BOTH founding violations were function-local, and a
module-level-only check would have reported zero.

TYPE_CHECKING-only imports are EXEMPT: they never execute. Note the limit that follows
from that — hoisting an import under `if TYPE_CHECKING:` satisfies this rule while a
`core/` signature still returns a `ui/` type. Green here means the runtime edge is gone,
not that the layering was fixed.

Scope is `core/` only. `adapters/inbound/` importing `ui/` is the composition a route
exists to do (the same carve-out SKUEL022 makes for `adapters/inbound/` → `adapters/`).

Fix: return domain values and let `ui/` build the display type. `core/ports/query_types`
row TypedDicts are the established carrier — 9 `ui/` modules already import them at
runtime (e.g. `ui/learning_loop/exercise_status.py` ← `ExerciseStatusRow`).

Suppress: # skuel-lint: disable=SKUEL032 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL032 -- <reason>""",
        "good": """# Service returns domain values; ui/ owns every presentation decision
from core.ports.query_types import LpActivePathProgress

def calculate(self, paths) -> list[LpActivePathProgress]:
    return [LpActivePathProgress(uid=p.uid, estimated_hours=p.estimated_hours or 0.0, ...)]

# ui/pathways/components.py
def to_active_path_data(row: LpActivePathProgress) -> ActivePathData:
    return ActivePathData(estimated_completion=f"{int(row['estimated_hours'])}h total", ...)""",
        "bad": """# Core service constructing a UI dataclass and formatting display strings
from ui.ui_types import ActivePathData  # even under TYPE_CHECKING this signature is wrong

def calculate(self, paths) -> list[ActivePathData]:
    # ...or hidden inside a function (still a runtime core→ui dependency):
    from ui.ui_types import ActivePathData
    return [ActivePathData(estimated_completion=f"{int(p.estimated_hours or 0)}h total", ...)]""",
    },
    "SKUEL033": {
        "title": "Above-Boundary Docstrings State Intent, Not Cypher",
        "severity": "WARNING",
        "description": """`docs/patterns/SERVICE_DOCSTRING_STYLE.md` has said since 2026-05 that
docstrings in `core/services/`, `core/orchestrator/`, `core/ports/`, and `core/models/`
describe INTENT in domain language, with mechanism living in the backend docstring. Its
own § Relationship to SKUEL021 called the gap out: "SKUEL021 will not fail your build if
you describe Cypher in a service docstring", and floated "a *warning-level* lint over
[the above-boundary trees] that flags Cypher-shaped fragments in docstrings" as the way to
close it. CLAUDE.md repeated the rule and the same caveat ("isn't lint-enforced"). This is
that lint.

Scope is the style guide's OWN table (§ Where this applies), not a fresh judgement — the
four trees whose "Cypher in docstrings OK?" cell reads No. `core/utils/` is EXCLUDED
because the same table answers Yes for it (USAGE EXAMPLES blocks are the teaching subject
there), and SKUEL021's docstring already names that tree as the reason its carve-out
exists. Measured at introduction: the excluded tree has zero head-position hits, so the
exclusion costs no coverage — it prevents a rule from contradicting the document it
enforces.

TWO SHAPES, both reading the same three-part test SKUEL030/SKUEL021 use through
`cypher_vocabulary.leading_cypher_clause` (uppercase clause + whitespace + operand):

1. HEAD — the docstring OPENS with a clause, i.e. describes ITSELF in mechanism terms.
2. QUERY BLOCK — two or more non-head lines are each themselves Cypher, i.e. the
   docstring HOSTS a query (classically indented under a `Pattern:` heading). Added in
   #875 after the style guide had named this shape in writing as a violation the rule did
   not catch. All three sites it found had DRIFTED from the backend they documented — one
   advertised a whole `entry` node where the backend returns 14 flat scalars, another a
   `$email`-keyed MATCH the backend writes as a WHERE, a third a `shared_count: 1`
   literal where the generator does a two-step aggregation. That is the style guide's own
   stated reason for the rule ("drifts from the backend, no enforced link"), measured.

A docstring that merely NAMES a clause mid-sentence ("returns the rows its RETURN clause
produces") is prose describing a neighbour, and is deliberately NOT flagged under either
shape — the distinction is the one `CYPHER_LEADING_CLAUSES` already draws, and the one
that keeps this rule from firing on `query_types.py`'s row-shape references, where the
alias IS the contract because nothing statically links it to a TypedDict key.

The block scan reads PHYSICAL SOURCE LINES, never the AST string value, so its results ARE
source line numbers. An AST string is a DECODED value: `clean=True` also dedents (reporting
one line early on a docstring whose quotes sit alone), and even `clean=False` has already
turned `\n` escapes into real newlines, which invented lines that do not exist and reported
past the end of the file. Both are one mistake — a string value's offsets are not source
coordinates. A decoded-to-source map would have grown a classifier; source lines remove
the mapping instead.

A line opening with a BACKTICK is a reference, never query text, and is skipped before any
counting. Earlier revisions stripped the literal markers and then matched, which turned
every sanctioned ``RETURN <alias>`` into candidate query text — two references separated by
a blank line, then two adjacent, which the run requirement could not see. Two consecutive
RETURN clauses cannot be one Cypher query. Removing the strip costs zero coverage: no real
site wraps its query lines in markers, and a ```cypher fence puts its own markers on
separate lines.

Four review rounds landed on this one helper (#875), each fix pinned by a test shaped like
the bug that prompted it, each fixture accidentally avoiding the next shape. The guard is
now a PROPERTY — every report must land inside its docstring's span on a non-blank line —
because a case list cannot anticipate the shape nobody has hit yet.

Known and deliberate limit: the block threshold is TWO clause lines IN ONE contiguous run
of non-blank lines, so a ONE-line query embedded mid-docstring stays legal, as does a
query split across a blank line. Both halves are load-bearing. A wrapped English sentence
puts a clause word at a line head with an operand after it, and the one-line threshold
measured 8 sites with 5 of them legitimate. The run requirement is what keeps a docstring
documenting TWO non-adjacent aliases — legitimate under the style guide — from reaching
the threshold on two prose references (Codex P2, #875); a query survives it because its
own continuations (WHERE / AND / an indented field list) are non-blank, while prose
separates paragraphs with blank lines. The failure direction is a miss, which is the
fail-safe one here given SKUEL033 DOES fail `--strict`, and both limits are asserted by
tests so a genuine improvement turns them red instead of reading as a regression.

Fix: say what the operation MEANS and what it guarantees. Note that `MERGE` carries real
upsert semantics — flattening it to "Create" loses the contract, so state the idempotency
instead.

Suppress: # skuel-lint: disable=SKUEL033 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL033 -- <reason>""",
        "good": '''async def record_view(self, user_uid, ku_uid, now, time_spent) -> Result[...]:
    """Record a user's visit to a KU; repeat visits accumulate count and time spent.

    One view record per user/KU pair, but NOT idempotent: every call increments
    the view count and adds to total time spent, so a retry double-counts
    engagement. The first-viewed timestamp is set once and survives later
    visits; the running view count comes back on the row.
    """''',
        "bad": '''async def record_view(self, user_uid, ku_uid, now, time_spent) -> Result[...]:
    """MERGE a VIEWED edge with timestamp and view-count tracking."""
    # The port now documents the backend's mechanism. It drifts the moment the
    # backend changes, and says nothing about what the caller is guaranteed.''',
    },
    "SKUEL034": {
        "title": "Never Sniff Entity Kind From a UID",
        "severity": "ERROR",
        "description": """ADR-013 (Addendum, reaffirmed 2026-07-03) and
`CURRICULUM_GROUPING_PATTERNS.md` § Two Sanctioned UID Forms both say it outright:
**UID spelling is provenance, not type information. Entity kind is determined by label,
`entity_type`, or edge — NEVER by UID string content.** Until this rule the statement was
prose only, enforced by review.

It had already failed once. `UserLearningIntelligence._get_knowledge_domain` grouped a
user's masteries "by domain" with `"tech" in knowledge_uid.lower()` /
`"python" in ...` / `"finance" in ...`, inventing a Domain no entity carries. Every
mastery fell into one bucket, so the two readings built on it were constant-valued. It
survived from the initial commit to 2026-08-27 (#1170), through a separator arc that saw
it (#1055) and left it as "residue for a ruling". This rule is that ruling made runnable.

SHAPE: a string-literal membership test against a uid expression —
`"lit" in uid`, `"lit" not in entity_uid`, and the same through a
`.lower()` / `.upper()` / `.strip()` / `.casefold()` unwrap. The comparator is matched by
NAME: exactly `uid`, or a `_uid` suffix. That is what separates the violation from
`"ku_x" in ku_uids`, membership in a COLLECTION of uids, which is ordinary and correct —
and `_uids` does not end in `_uid`, so the plural is excluded structurally, not by a list.

THE PLURAL EXEMPTION DOES NOT SURVIVE SERIALIZATION. The builtins `str` / `repr` /
`ascii` / `format(uids)` (either arity), the method spellings
`"{}".format(uids)` and `", ".join(uids)` (every argument, keywords included), and
`f"{uids}"` all render a collection back into ONE string, so `in`
against the result is a substring test again — reading the same uid spelling the singular
form reads. On that path both singular and plural names are flagged. Not hypothetical: the
first cut of this rule measured zero and MISSED a live violation,
`"programming" in str(user_context.mastered_knowledge_uids)` in
`learning_state_analyzer.py`, feeding recommendation relevance scoring (Codex, #1194). It
matched only the `ku.programming.*` uids an author happened to group under that namespace,
so a learner's "technical affinity" read an author's GROUPING HINT rather than anything
they had done — ADR-013's failure mode exactly.

WHERE THE ENUMERATION STOPS, and why it is an enumeration at all. Covered: the
builtins (`str`/`repr`/`format`, either arity), the method spellings
(`"{}".format(...)`, `join`, `dumps`, `pformat` — every argument AND keyword, since the
receiver is the template and the value is an argument), f-strings, and language-level
string construction (`"%s" % uid`, `"ku:" + uid`, including the `% (a, b)` tuple form).
Review found three of these one at a time (#1194), so the branches are now organised by
WHERE THE VALUE SITS — receiver, argument, or operand — rather than by call spelling,
which is what makes them cover forms nobody has written yet.

KNOWN AND ACCEPTED MISS: a loop variable EMBEDDED in a comprehension's element, as in
`str([(u, title) for u in entity_uids])`. Only the identity form (`u for u in
entity_uids`) traces back to the iterable; catching the embedded one means binding `u` to
its iterable and following that alias through arbitrary nesting — variable tracking, not
a shape test, which this linter declines by ruling. The failure direction is a MISS, the
safe one for an ERROR gate: the alternative over-approximates, and a false positive
blocks CI on correct code.

The tempting generalisation — walk the whole right-hand side for any uid-ish name — is
WRONG, and measurably so: `"a" in mapping[uid]` is a dict lookup and `"revision" in
get_title(uid)` tests a title, neither of which reads uid spelling. Both would be false
positives, and a false positive on an ERROR rule blocks CI. So the set is finite and
deliberately so: this rule is a GUARD against the shape that has no legitimate form, not
a proof that no uid can ever reach an `in`.

Note the gates, which are load-bearing rather than incidental. `%`/`+` count as string
building only when one LEAF is a string literal — the check runs over the FLATTENED
operand tree, because `"a:" + "b:" + uid` nests BinOps and neither immediate side of the
outer node is the literal or the uid. Without the literal gate,
`"x" in (a_uids + b_uids)` — list concatenation followed by ordinary membership — would
be flagged, and `%` on numbers is modulo.

And `str.format` on a LITERAL template is NARROWED to the arguments the template actually
renders: `"constant".format(uid)` and `"{name}".format(name="x", other=uid)` render no
uid, so flagging them would be a false positive on an ERROR rule — the direction that
blocks CI. The narrowing is skipped, not guessed, whenever it cannot be trusted: a
non-literal template, a `*args`/`**kwargs` spread (which breaks the positional indexing
the template maps onto), or a template that will not parse. Falling back
over-approximates, which for a NARROWING is the safe direction — it can only re-include
an argument, never hide one. `join`/`dumps`/`pformat` are never narrowed; they render
everything they are given.

A format FIELD can also select the uid itself — `"{0.entity_uid}".format(record)` — where
the AST argument only ever names `record`. The attribute/item path after a field's base is
therefore read from the template. The BASE is deliberately not: it is resolved through the
argument actually passed, which is more accurate than its spelling and keeps the rule off
`"{uid}".format(uid=title)`.

`format_map` is read the same way, and a container LITERAL argument is expanded on the
rendering path — `", ".join([a_uid, b_uid])` and `"{v}".format_map({"v": uid})` carry the
value inside the literal, so the argument itself names no uid. That expansion is
deliberately confined to the rendering path: a bare `"a" in {"a": uid}` is KEY membership,
not a substring test, and must keep falling through. The same expansion runs over the
`%`/`+` leaves, which is what reads the mapping form `"%(u)s" % {"u": uid}`. A
comprehension contributes its ELEMENT expression, and a container transform
(`sorted`/`list`/`map`/…) its arguments — an ALLOWLIST, because
`", ".join(get_titles(ku_uids))` renders titles, so "any call taking a uid argument"
would be a false positive. Expansion is RECURSIVE and applies to every rendering site
alike — call arguments, `%`/`+` leaves, f-string values, and a serialized container —
because the wrappers nest (`", ".join(sorted(set(ku_uids)))` is three deep) and because a
capability added on one branch and not its sibling is how three of these gaps arose.

Two Python semantics the expansion respects, because getting either backwards flips the
rule's answer. A COMPREHENSION is materialised, so rendering it renders its elements; a
GENERATOR is not — `repr(x.uid for x in rows)` produces `<generator object ...>` and no
uid spelling reaches the string — so its element counts only where something ITERATES it
(`join`, or a transform). And a comprehension contributes the collection it iterates only
in the IDENTITY form: `u for u in ku_uids` renders what `ku_uids` would, while
`get_title(u) for u in ku_uids` renders titles. A mapping VIEW (`d.values()`) exposes the receiver's own contents, so it
resolves to the receiver. The same eager/lazy split applies to the
transforms themselves — `sorted`/`list`/`set`/`tuple`/`frozenset` materialise, while
`reversed`/`map`/`filter`/`enumerate`/`zip` only produce an iterator whose repr is what
`str()` would render. And a rendering call's RECEIVER is rendered too: `uid.format()`
returns the uid's own text and `uid.join(parts)` puts it between them — unless the joined
literal holds fewer than two elements, where the separator lands nowhere.
Value-SELECTING expressions are read branch by branch — `uid if record else ""` and
`uid or ""` are ordinary optional-value idioms — each branch judged by the same
singular/serialized rule, so choosing between two collections stays ordinary membership.

ALL THREE MAPPING FORMS narrow by their template, and all three read attribute paths in
it: `format`, `format_map`, and `%`. WHAT a mapping contributes differs per call, and each
answer is Python semantics rather than a choice: `join` iterates KEYS (so
`",".join({"k": uid})` produces `"k"` and the value is inert), `format_map` looks VALUES
up by key, and `format`/`dumps`/`pformat` render the mapping whole. A `%` template has
three outcomes for the same reason — named conversions narrow to those keys, a positional
`%s` consumes the mapping whole, and a template with NO conversion (`"%%(unused)s"`, where
`%%` is a literal percent) renders nothing from it at all.

DELIBERATELY OUT OF SCOPE — prefix and segment reads. `uid.startswith(prefix)` and
`uid.split(".")[1]` cannot be judged without knowing what the branch does with the answer,
which is flow analysis this linter does not do. A sanctioned site of those shapes says so
in its own docstring, as `parse_calendar_item_uid` does (it parses a wire format the app
itself mints, not an entity uid); covering them would buy suppressions and no findings. The boundary here is deliberate: this rule takes the shape that has no
legitimate form, and leaves the shapes whose legitimacy is contextual to review.

MEASURED AT INTRODUCTION: ONE hit — the serialized one above, fixed in the same
change — and zero after it, across `core/`, `adapters/`, `ui/`, `scripts/`,
`services_bootstrap/`. The zero is earned, not bought with suppressions, of which this
rule needs none. Tests are OUT of scope, and the two hits there show why: both are
`assert "..." not in uid` pinning what a UID GENERATOR must not emit. Asserting on uid
content is how you test the generator; branching on it in production is the bug.

Fix: read the field that carries the fact. A mastery's subject area is
`Mastery.sel_category`; an entity's kind is `entity_type` or its Neo4j label; a
relationship's meaning is the edge. If no field carries it, the fact does not exist yet —
add it to the model rather than encoding it in a string.

A line suppression is honoured anywhere on the comparison's SPAN, and the violation is
reported at the OPERAND line rather than the node's start — a wrapped comparison begins at
the string literal, which is neither where the uid is nor where a reader puts the comment.

Suppress: # skuel-lint: disable=SKUEL034 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL034 -- <reason>""",
        "good": """# The record carries the fact; read it.
by_area: dict[str, list[Mastery]] = defaultdict(list)
for mastery in self.current_masteries.values():
    by_area[mastery.sel_category].append(mastery)""",
        "bad": """# Invents a Domain out of uid spelling. "ku.finance.budgeting" and
# "ku.household.budgeting" are grouped by two authors' namespaces and land in
# different buckets — and neither carries a Domain at all.
if "tech" in knowledge_uid.lower() or "python" in knowledge_uid.lower():
    return Domain.TECHNOLOGY
elif "finance" in knowledge_uid.lower():
    return Domain.FINANCE""",
    },
    "SKUEL035": {
        "title": "Request Is Imported From adapters.inbound.fasthtml_types",
        "severity": "ERROR",
        "description": """`adapters/inbound/fasthtml_types.py` re-exports the concrete Starlette
`Request` class so every route handler annotates the same name through the one hexagonal
boundary module (with `RouteDecorator`, `FastHTMLApp`, `Response`). `fasthtml.common`,
`fasthtml.core` and `starlette.requests` hand out the same class through other doors, and a
tree with two doors grows a third: a new file copies whichever import it saw last.

Scope: `adapters/inbound/` (the re-export module itself excepted). Two shapes, both at
their own line: an import of the name `Request` from any module other than
`adapters.inbound.fasthtml_types`, and an attribute-qualified use — `starlette.requests.Request`,
`fasthtml.common.Request`, `sr.Request` after `import starlette.requests as sr` — whose base
is not the door (SKUEL020 accepts the fully-qualified Starlette annotation, so without this
half a module import would pass both rules); a quoted annotation is parsed and walked the
same way. The door is resolved through the file's own imports, never by spelling. Only the
name `Request` — `Response`, `JSONResponse` and the FastHTML tags keep their usual sources.

Fix: `from adapters.inbound.fasthtml_types import Request` (a runtime import — a handler
annotation is evaluated at registration).

Suppress: # skuel-lint: disable=SKUEL035 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL035 -- <reason>""",
        "good": """from fasthtml.common import Div, Span

from adapters.inbound.fasthtml_types import Request""",
        "bad": """from fasthtml.common import Div, Request, Span  # a second door to the same class""",
    },
    "SKUEL036": {
        "title": "A Role-Gated Handler Never Authenticates Twice",
        "severity": "ERROR",
        "description": """A handler decorated with `@require_admin` / `@require_teacher` /
`@require_role(...)` has already been authenticated by the decorator,
which also fetched the caller and injected it as `current_user`. Calling
`require_authenticated_user(request)` inside such a handler is a second authentication of
the same request — a redundant session read, and two spellings of "who is calling" in one
function, so a reader has to check that they agree (AUTH_PATTERNS.md § Pattern 3, "Do not
mix patterns").

Scope: `adapters/inbound/`. Flags every `require_authenticated_user(...)` call whose
enclosing function carries a role decorator, at the call line. Both names are resolved
through the file's `from … import … as …` bindings, so an alias neither hides the gate nor
the call. A handler with no role decorator is Pattern 1 and untouched.

Fix: `user_uid = UserUID(current_user.uid)`; or delete the call when its value was unused.

Suppress: # skuel-lint: disable=SKUEL036 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL036 -- <reason>""",
        "good": """@rt("/teaching/students/content")
@require_role(UserRole.TEACHER, get_user_service)
async def teaching_students_content_fragment(request: Request, current_user: Any = None):
    user_uid = UserUID(current_user.uid)
    result = await orchestrator.get_students_summary(teacher_uid=user_uid)""",
        "bad": """@rt("/teaching/students/content")
@require_role(UserRole.TEACHER, get_user_service)
async def teaching_students_content_fragment(request: Request, current_user: Any = None):
    user_uid = require_authenticated_user(request)  # the decorator already did this
    result = await orchestrator.get_students_summary(teacher_uid=user_uid)""",
    },
    "SKUEL037": {
        "title": "Errors.not_found Takes a Resource Name, Not a Sentence",
        "severity": "ERROR",
        "description": """`Errors.not_found(resource, identifier=None, *, reason=None)` interpolates
`resource` into three places: the developer `message` ("Task not found: t1", for logs),
the client-facing `user_message` ("The requested Task could not be found", the JSON body's
`message` and the `X-Toast-Message` header) and the `code` (`NOT_FOUND_TASK`). A sentence
passed as `resource` reaches users doubled ("The requested Path step ps_x not found could
not be found"), puts a UID and spaces into the code, and — where one refusal branch says
"not found" and another names a different reason — lets a caller tell "exists but not
yours" from "missing". `reason=` exists for the diagnosis: it lands in `details["reason"]`
only, never in anything a client reads.

Flags, in `core/`, `adapters/` and `ui/` (tests excluded):
- a `resource` (positional 0 or `resource=`) that is an f-string, a call (`str(e)`,
  `"...".format(...)`), a `+` / `%` expression, or a string literal containing "found";
- an `identifier` (positional 1 or `identifier=`) whose literal text contains "not found"
  — the same sentence moved one slot over.
A name, an attribute (`self.config_lookup_label`, `self.label.value`) or a plain literal
("Task", "Group membership") passes.

Fix: `Errors.not_found("Task", uid)`; the diagnosis goes in `reason=`.

Suppress: # skuel-lint: disable=SKUEL037 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL037 -- <reason>""",
        "good": """return Result.fail(
    Errors.not_found("Submission", report_uid, reason=f"teacher {teacher_uid} has no review access")
)""",
        "bad": """return Result.fail(
    Errors.not_found(f"Teacher {teacher_uid} does not have review access to submission {report_uid}")
)""",
    },
    "SKUEL038": {
        "title": "No Uncalled Reference to the Process Clock",
        "severity": "ERROR",
        "description": """Ruff's `DTZ` rules see a *call*: `date.today()`, `datetime.now()`. A reference
handed on uncalled — `Field(default_factory=date.today)`, a stamp factory in a table, a
callable default — reads the process's clock just the same, and no ruff rule sees it. On a
laptop seven hours east of UTC, such a stamp is stored seven hours ahead (ADR-089).

Flags every `date.today`, `datetime.now`, `datetime.utcnow` and `datetime.today` that is
not the function of a call, at the reference's line. The names are resolved through the
file's own imports: `from datetime import date as _d`, `import datetime as dt`.

Scope: the trees `DTZ` covers in pyproject.toml — all but `tests/` — as far as this linter
reads them (`scripts/migrations/` is outside every SKUEL rule).

Fix: the present moment is `now_utc` (core.utils.timestamp_helpers); "today" is today in a
zone — `today_in_current_zone` (core.utils.zone_context), or `today_in(zone)`.

Suppress: # skuel-lint: disable=SKUEL038 -- <reason>
File-level: # skuel-lint: disable-file=SKUEL038 -- <reason>""",
        "good": """created_at: datetime = field(default_factory=now_utc)
start_date: date = Field(default_factory=today_in_current_zone)""",
        "bad": """created_at: datetime = field(default_factory=datetime.now)  # the host's wall clock
start_date: date = Field(default_factory=date.today)  # the host's day""",
    },
}


@dataclass
class Violation:
    """A linting violation."""

    file_path: Path
    line_number: int
    column: int
    severity: Severity
    rule_id: str
    message: str
    suggestion: str
    fix_available: bool = False
    original_text: str = ""
    fixed_text: str = ""
    line_content: str = ""  # The actual line of code
    # Inclusive 1-based line range where a `# skuel-lint: disable=` comment is
    # honored for this violation. None → exactly line_number (the default for
    # single-line constructs). Rules over multi-line headers (SKUEL005 defs,
    # SKUEL017 excepts) set this to the full header span so a suppression
    # survives ruff-format wrapping the statement (the #590 stranding class);
    # the SKUEL026 audit reads the SAME span, keeping checker and audit in
    # lockstep.
    suppression_span: tuple[int, int] | None = None


@dataclass
class SuppressionComment:
    """A genuine `# skuel-lint: disable[-file]=SKUELXXX` comment found by tokenize.

    `used` is set by the suppression audit: True iff the named rule would fire at
    this line (line-level) / anywhere in this file (file-level) with suppressions
    ignored — i.e. the comment actually suppresses something.
    """

    file_path: Path  # relative to project root, like Violation.file_path
    line_number: int
    rule_id: str
    file_level: bool
    line_content: str = ""
    used: bool = False


@dataclass
class HiddenSuppressionMarker:
    """A line-level `# skuel-lint: disable=SKUELXXX` marker that is NOT a comment —
    it sits inside a string literal or docstring on that physical line.

    `_is_line_suppressed` is a raw substring test, so such a marker still silences
    a line-based rule that fires on its line, yet it is no `SuppressionComment`:
    it never enters `LintResult.suppressions` (the `N active (N used)` count keeps
    its meaning) and earns no `used` credit. The SKUEL026 audit collects these so
    it can flag the ones that actually silence something — an exemption nobody
    can log or audit is the hole, not the marker text. File-level markers inside
    strings are inert by construction (`_is_file_suppressed` reads only real
    comment tokens) and are not collected.
    """

    file_path: Path  # relative to project root, like Violation.file_path
    line_number: int
    rule_id: str
    line_content: str = ""


@dataclass
class LintResult:
    """Results from linting."""

    violations: list[Violation] = field(default_factory=list)
    suppressions: list[SuppressionComment] = field(default_factory=list)
    # (file, rule id, "ExcType: message") for every checker that RAISED — the
    # file went unchecked by that rule, so the run fails (exit 2) regardless of
    # --strict. Rule id is SkuelLinter.READ_FAILURE_ID when the file itself
    # could not be read.
    internal_errors: list[tuple[Path, str, str]] = field(default_factory=list)
    files_scanned: int = 0
    scan_time_ms: float = 0.0

    @property
    def has_critical(self) -> bool:
        return any(v.severity == Severity.CRITICAL for v in self.violations)

    @property
    def has_error(self) -> bool:
        return any(v.severity == Severity.ERROR for v in self.violations)

    @property
    def has_warning(self) -> bool:
        return any(v.severity == Severity.WARNING for v in self.violations)

    def exit_code(self, strict: bool) -> int:
        """Process exit code for this result — THE one severity ladder.

        2 — an internal error (a rule crashed, so a file went unchecked) or any
        CRITICAL/ERROR violation; 1 — WARNING violations under --strict;
        0 — otherwise. INFO never fails a run. Both output paths (``print_report``
        and ``--json``) read this, so they cannot disagree.
        """
        if self.internal_errors or self.has_critical or self.has_error:
            return 2
        if strict and self.has_warning:
            return 1
        return 0

    def by_severity(self, severity: Severity) -> list[Violation]:
        return [v for v in self.violations if v.severity == severity]

    def by_file(self) -> dict[Path, list[Violation]]:
        """Group violations by file for easier reading."""
        result: dict[Path, list[Violation]] = {}
        for v in self.violations:
            if v.file_path not in result:
                result[v.file_path] = []
            result[v.file_path].append(v)
        return result

    def by_rule(self, rule_id: str) -> list[Violation]:
        return [v for v in self.violations if v.rule_id == rule_id]


# Per-file node index: every node of a parsed tree bucketed by its EXACT class,
# each entry tagged with its position in the one `ast.walk` that built the index.
# Built by `SkuelLinter._build_node_index`, read through `SkuelLinter._nodes`.
NodeIndex = dict[type[ast.AST], list[tuple[int, ast.AST]]]
_N = TypeVar("_N", bound=ast.AST)


class SkuelLinter:
    """
    Unified SKUEL linter combining architecture and pattern rules.

    Design principles:
    - High-value rules only (no pedantic checks)
    - Auto-fix where possible
    - Clear, actionable suggestions
    - Minimal false positives
    """

    # Excluded directory names live in quality_discovery.EXCLUDED_DIR_NAMES —
    # the shared vocabulary (segment-matched; see that module for the
    # substring-bug history). Only the lint-specific scope stays here:

    # Root-relative path prefixes excluded as a unit.
    EXCLUDED_PATH_PREFIXES: ClassVar[tuple[str, ...]] = (
        "scripts/migrations",  # Migration scripts document old patterns
        "scripts/lint_skuel",  # Linter files document patterns they check
    )

    # Parallel-sweep policy (`_worker_count`), when no `jobs` is given. Per-file
    # work is independent, so a sweep shards across processes and merges in
    # file order. Below PARALLEL_MIN_FILES it stays serial: a pre-commit-sized
    # `--staged` selection is done before a pool would pay for itself, and a
    # tmp-tree test run stays in-process. Above it, one worker per CPU up to
    # PARALLEL_MAX_WORKERS — the measured knee on the full sweep, past which
    # the serial SKUEL026 audit is what remains. Jobs are chunks of
    # PARALLEL_CHUNK_FILES so files of very different sizes still balance.
    PARALLEL_MIN_FILES: ClassVar[int] = 32
    PARALLEL_MAX_WORKERS: ClassVar[int] = 12
    PARALLEL_CHUNK_FILES: ClassVar[int] = 16

    def _is_excluded(self, py_file: Path) -> bool:
        """True if the file lives under an excluded directory / path prefix."""
        rel = py_file.relative_to(self.root_dir)
        return is_excluded(rel, path_prefixes=self.EXCLUDED_PATH_PREFIXES)

    @staticmethod
    def _is_test_file(file_path: Path) -> bool:
        """True for a test module — the scope most rules skip.

        Exactly pytest's collection scope: ``testpaths = ["tests"]`` in
        pyproject, so a module is a test iff it lives under a ``tests``
        directory. Not a filename shape — ``scripts/`` holds CLI diagnostics
        named ``test_*.py`` / ``*_test.py`` (``scripts/smoke_test.py``) and
        seeders whose names merely contain ``test_``; no runner collects them,
        and they are production code to every non-test rule. One owner, so the
        test harness's scope mirror reads this predicate instead of a copy.
        """
        return "tests" in file_path.parts

    # Rules that honor `# skuel-lint: disable[-file]=SKUELXXX` — exactly the set
    # whose checkers call _is_line_suppressed/_is_file_suppressed. A suppression
    # comment naming any OTHER rule does nothing and is flagged by SKUEL026.
    # Guarded against drift by test_lint_skuel.py (source-scan of the call sites).
    SUPPRESSIBLE_RULES: ClassVar[frozenset[str]] = frozenset(
        {
            "SKUEL005",
            "SKUEL011",
            "SKUEL012",
            "SKUEL013",
            "SKUEL014",
            "SKUEL015",
            "SKUEL016",
            "SKUEL017",
            "SKUEL018",
            "SKUEL019",
            "SKUEL020",
            "SKUEL021",
            "SKUEL022",
            "SKUEL023",
            "SKUEL024",
            "SKUEL025",
            "SKUEL027",
            "SKUEL028",
            "SKUEL029",
            "SKUEL030",
            "SKUEL031",
            "SKUEL032",
            "SKUEL033",
            "SKUEL034",
            "SKUEL035",
            "SKUEL036",
            "SKUEL037",
            "SKUEL038",
        }
    )

    # Deliberately looser than the exact substring the checkers match, so typos
    # ("#skuel-lint:disable=...", stray spaces) are DISCOVERED and then reported
    # as unused by SKUEL026 instead of silently doing nothing.
    _SUPPRESSION_COMMENT_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"#\s*skuel-lint:\s*disable(?P<filelevel>-file)?\s*=\s*(?P<rule>SKUEL\d{3})"
    )

    # Domain backends that legitimately extend UniversalNeo4jBackend
    CURRICULUM_BACKENDS: ClassVar[list[str]] = [
        "neo4j/backends/",  # All 27 domain backends live in the backends/ cluster package
    ]

    RICH_ONLY_WHITELIST: ClassVar[tuple[str, ...]] = (
        "core/services/user/unified_user_context.py",
        "core/services/user/user_context_populator.py",
    )

    # Rules whose checkers consume the shared AST. `_lint_file` parses each file
    # ONCE and hands the tree to these checkers (None on SyntaxError — every AST
    # rule skips unparseable files; ruff flags the syntax error anyway). The list
    # gates the parse itself: a run filtered to purely line-based rules (e.g. the
    # SKUEL026 shadow-lint of a file whose only suppression names SKUEL012) never
    # pays for a parse.
    AST_RULE_IDS: ClassVar[frozenset[str]] = frozenset(
        {
            "SKUEL001",
            "SKUEL002",
            "SKUEL005",
            "SKUEL013",
            "SKUEL014",
            "SKUEL017",
            "SKUEL020",
            "SKUEL021",
            "SKUEL022",
            "SKUEL023",
            "SKUEL024",
            "SKUEL025",
            "SKUEL027",
            "SKUEL028",
            "SKUEL029",
            "SKUEL030",
            "SKUEL032",
            "SKUEL033",
            "SKUEL034",
            "SKUEL035",
            "SKUEL036",
            "SKUEL037",
            "SKUEL038",
        }
    )

    # Rules excluded from default sweeps — run only when named explicitly via
    # --rule. For audits whose hit count is far too large to block on; the staged
    # path is CYP003's: codify now, shrink the debt, then promote by removing the
    # rule from this set. Currently empty — SKUEL029 (the ~215-site 2026-07 audit)
    # was promoted to ERROR on 2026-07-18 after the reduction arc hit 0 (#679-#696).
    OPT_IN_RULES: ClassVar[frozenset[str]] = frozenset()

    # The inbound/presentation layers: HTTP routes and the renderers they hand FTs
    # to. Repo-relative path prefixes, matched against `rel_path.as_posix()`.
    #
    # Gates SKUEL007/013/014 (raw error / relationship / entity strings) and, since
    # the raw-Cypher scope extension, SKUEL001/021 as well — routes orchestrate and
    # UI renders; neither authors Cypher, exactly as core/ does not (ADR-044).
    #
    # A ClassVar rather than an inline literal so `_lint_file` and the scope mirror
    # in tests/unit/scripts/test_lint_skuel.py read the SAME tuple. They had already
    # drifted (the mirror carried a phantom "api/" prefix for a directory that does
    # not exist, so three tests asserted a scope production never had).
    INBOUND_LAYER_PREFIXES: ClassVar[tuple[str, ...]] = ("adapters/inbound/", "ui/")
    # SKUEL035 / SKUEL036: the route layer proper — handlers and their imports.
    ROUTE_LAYER_PREFIX: ClassVar[str] = "adapters/inbound/"
    # SKUEL037: every first-party tree that builds an error a client can read.
    NOT_FOUND_SHAPE_TREES: ClassVar[tuple[str, ...]] = ("core/", "adapters/", "ui/")

    # SKUEL038: what reads the process's clock on each class of the `datetime` module.
    CLOCK_READS: ClassVar[dict[str, frozenset[str]]] = {
        "date": frozenset({"today"}),
        "datetime": frozenset({"now", "utcnow", "today"}),
    }

    # SKUEL019: Credential keys that must route through get_credential().
    #
    # Mirrored from `core/config/credential_store.py::CREDENTIAL_CATALOG`.
    # The linter deliberately has no runtime dependency on `core/`, so the catalog
    # is duplicated here and pinned by `test_credential_catalog_drift.py`.
    # Keep both in sync — add a new credential to CREDENTIAL_CATALOG and the test
    # will tell you to mirror it here.
    CREDENTIAL_CATALOG: ClassVar[frozenset[str]] = frozenset(
        {
            "NEO4J_PASSWORD",
            "SESSION_SECRET_KEY",
            "SIGNUP_INVITE_CODE",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "HF_API_TOKEN",
            "DEEPGRAM_API_KEY",
            "FIREFLY_APP_KEY",
            "FIREFLY_DB_PASSWORD",
            "FIREFLY_PAT_PERSONAL",
            "FIREFLY_PAT_SKUEL",
            "STRIPE_WEBHOOK_SECRET",
            "RESEND_API_KEY",
            "TEST_ADMIN_PASSWORD",
            "TEST_USER_PASSWORD",
        }
    )

    # SKUEL019: Names that match this regex but aren't in CREDENTIAL_CATALOG are
    # flagged as warnings — they're credential-shaped and probably belong in the
    # catalog. Matches `_(PASSWORD|TOKEN|API_KEY|SECRET|AUTH|PAT)` followed by
    # end-of-string or another underscore. So `SESSION_SECRET_KEY` matches via
    # `_SECRET_`, `FIREFLY_PAT_PERSONAL` matches via `_PAT_`, while
    # `SKUEL_CREDENTIAL_BACKEND` and `INGESTION_PATH` don't match anything.
    CREDENTIAL_SHAPE_RE: ClassVar[str] = r"_(PASSWORD|TOKEN|API_KEY|SECRET|AUTH|PAT)(?:_|$)"

    # SKUEL019: Files where raw env reads ARE the implementation. The funnel reads
    # env internally; the keychain migration script parses env-shaped files;
    # everything else routes through get_credential().
    CREDENTIAL_PLUMBING_FILES: ClassVar[tuple[str, ...]] = (
        "core/config/credential_store.py",
        "core/config/credential_setup.py",
        "scripts/migrate_secrets_to_keychain.py",
    )

    # SKUEL023 used to carry a facade allowlist — a parked-debt register that let
    # named `core/` paths keep a concrete-adapter annotation. It is GONE (SoC arc
    # PR 7, 2026-07-27): PR 6 removed the KU / PS / LP entries and PR 7 removed the
    # last three (`core/services/user/`, `core/services/insight/`,
    # `core/services/user_service.py` — InsightBackend + UserContextQueryExecutor).
    # Every site they covered now types against a core/ports protocol, each proven
    # satisfiable by the injected object with an `x: Protocol = concrete` MyPy probe.
    #
    # The mechanism was deleted with the last entry rather than left as two empty
    # tuples: an allowlist nobody is on is a branch that can never fire, and this
    # codebase has repeatedly found such guards to be vacuous. SKUEL023 is now
    # unconditional in `core/`, and "facade IS the contract" (CLAUDE.md) stays true
    # of the route→service boundary only — it never licensed a concrete
    # `self.backend`. Pinned by TestSKUEL023::test_no_core_path_is_allowlisted.

    # SKUEL023: suffix heuristic — only annotations whose bare type name ends in one
    # of these is treated as a "backend-like" adapter export. Naturally excludes
    # enums (e.g. QueryOptimizationStrategy), configs, dataclasses, and other pure
    # data that legitimately crosses the boundary as a type.
    SKUEL023_BACKEND_SUFFIXES: ClassVar[tuple[str, ...]] = (
        "Backend",
        "Executor",
        "Adapter",
        "Repository",
        "Client",
        "Driver",
    )

    # SKUEL023 third trigger: the generic bases that declare a `backend` attribute
    # typed by their FIRST type parameter. Verified against the module each name must
    # come from — matching a base by bare name is how four different `_AnalyticsMixin`
    # classes would become one. An unrecognised import path fails OPEN (the class is
    # simply not inspected), never closed.
    SKUEL023_BACKEND_GENERIC_BASES: ClassVar[dict[str, str]] = {
        "BaseService": "core.services.base_service",
        "BaseAIService": "core.services.base_ai_service",
        "BaseAnalyticsService": "core.services.base_analytics_service",
        "BaseRelationshipAnalyticsService": "core.services.base_analytics_service",
        "BasePlanningService": "core.services.base_planning_service",
    }

    # SKUEL018: UserContext fields that default to None at standard depth and are
    # populated only by build_rich(). Field → (strict_accessor, graceful_accessor).
    # Strict raises at standard depth; graceful returns an empty container. Fields
    # with per-key accessors (e.g. get_tasks_for_goal(uid)) also have dict-level
    # strict accessors listed here. graceful=None for scalar fields where a
    # standard-depth read is a bug.
    #
    # Canonical source of truth: `RichUserContext.RICH_ONLY_FIELDS` in
    # `core/services/user/unified_user_context.py`. Mirrored here because the
    # linter deliberately has no runtime dependency on `core/`. Keep both in
    # sync — `test_user_context_rich_only_drift.py` pins the contract.
    RICH_ONLY_ACCESSORS: ClassVar[dict[str, tuple[str, str | None]]] = {
        "tasks_by_goal": ("get_tasks_by_goal()", "tasks_by_goal_or_empty()"),
        "habits_by_goal": ("get_habits_by_goal()", "habits_by_goal_or_empty()"),
        "at_risk_habits": (
            "get_habits_needing_reinforcement()",
            "at_risk_habits_or_empty()",
        ),
        "blocked_task_uids": ("get_blocked_tasks()", "blocked_task_uids_or_empty()"),
        "principle_guided_choice_counts": (
            "get_principle_guided_choice_counts()",
            "principle_guided_choice_counts_or_empty()",
        ),
        "principle_choice_satisfaction_avg": (
            "get_principle_choice_satisfaction_avg()",
            "principle_choice_satisfaction_avg_or_empty()",
        ),
        "recent_principle_aligned_choices": (
            "get_recent_principle_aligned_choices()",
            "recent_principle_aligned_choices_or_empty()",
        ),
        "principle_integration_score": ("get_principle_integration_score()", None),
    }

    RICH_ONLY_FIELDS: ClassVar[frozenset[str]] = frozenset(RICH_ONLY_ACCESSORS)

    def __init__(
        self,
        root_dir: Path,
        target_path: str | None = None,
        rules_filter: list[str] | None = None,
        changed_files: list[Path] | None = None,
        ignore_suppressions: bool = False,
        jobs: int | None = None,
    ) -> None:
        self.root_dir = root_dir
        self.target_path = target_path
        self.rules_filter = rules_filter
        self.changed_files = changed_files
        # Shadow-lint mode for the SKUEL026 suppression audit: rules behave as if
        # no suppression comments existed, so the audit can see what WOULD fire.
        self.ignore_suppressions = ignore_suppressions
        # Worker processes for the sweep: None = the PARALLEL_* policy, 1 = serial.
        self.jobs = jobs
        self.result = LintResult()
        # Per-file memo for _inert_string_constant_ids — SKUEL001 and SKUEL021
        # share the same inert-docstring walk over the same tree. Keyed by the
        # tree OBJECT (identity compare on a held strong ref, so a recycled
        # id() can never alias two trees).
        self._inert_ids_memo: tuple[ast.AST, set[int]] | None = None
        # Per-file node index — the ONE ast.walk per file every AST rule reads
        # through `_nodes` (see `_node_index_for`). Same identity-keyed shape.
        self._node_index_memo: tuple[ast.AST, NodeIndex] | None = None
        self._comment_lines_memo: tuple[str, dict[int, str]] | None = None

    @staticmethod
    def _git_changed_files(root_dir: Path, staged_only: bool = False) -> list[Path] | None:
        """Get Python files changed via git. Returns None if git is unavailable."""
        try:
            # --relative: git prints paths relative to the REPO ROOT by default,
            # but root_dir here is app/ (a subdirectory of the repo). Without it,
            # every path fails the .exists() join below and the mode silently
            # lints nothing. --relative re-roots paths to cwd AND excludes
            # changes outside it — both exactly what we want.
            if staged_only:
                cmd = ["git", "diff", "--relative", "--name-only", "--cached", "--diff-filter=ACMR"]
            else:
                cmd = [
                    "git",
                    "diff",
                    "--relative",
                    "--name-only",
                    "main...HEAD",
                    "--diff-filter=ACMR",
                ]
            result = subprocess.run(cmd, capture_output=True, text=True, cwd=root_dir, timeout=5)
            if result.returncode != 0:
                return None
            files = []
            for line in result.stdout.strip().splitlines():
                if line.endswith(".py"):
                    full_path = root_dir / line
                    if full_path.exists():
                        files.append(full_path)
            return files
        except subprocess.TimeoutExpired, FileNotFoundError:
            return None

    def lint(self) -> LintResult:
        """Run all linting rules."""
        start_time = time.time()
        python_files = self._find_python_files()
        self.result.files_scanned = len(python_files)

        workers = self._worker_count(len(python_files))
        if workers == 1:
            for file_path in python_files:
                self._lint_file(file_path)
        else:
            self._lint_files_in_parallel(python_files, workers)

        # SKUEL026 suppression audit — skipped in shadow mode (the audit's own
        # re-lint) and when a --rule filter excludes it. Serial by construction:
        # it reads the merged main-run violations.
        if not self.ignore_suppressions and self._should_run_rule("SKUEL026"):
            self._audit_suppressions(python_files)

        self.result.scan_time_ms = (time.time() - start_time) * 1000
        return self.result

    def _worker_count(self, file_count: int) -> int:
        """Processes for the sweep: ``jobs`` when given (1 = serial), else the
        PARALLEL_* policy — serial under the threshold, one per CPU up to the cap."""
        if self.jobs is not None:
            return max(1, self.jobs)
        if file_count < self.PARALLEL_MIN_FILES:
            return 1
        return min(os.process_cpu_count() or 1, self.PARALLEL_MAX_WORKERS)

    def _lint_files_in_parallel(self, python_files: list[Path], workers: int) -> None:
        """The per-file sweep across ``workers`` processes, merged in file order.

        Every file is linted exactly as the serial loop lints it: the same
        `_lint_file`, on a linter each worker builds from this one's constructor
        arguments (the per-file memos are per-instance, and no other state
        crosses files). ``map`` yields chunks in submission order, so the merged
        violations are the serial result, order included — the report and
        ``--json`` cannot tell the two apart. A worker that dies propagates as
        ``BrokenProcessPool``: no fallback, because a crashed worker is not a
        verdict and the run must fail loudly rather than read as clean.
        """
        job = _LintJob(self.root_dir, self.rules_filter, self.ignore_suppressions)
        chunks = [
            python_files[i : i + self.PARALLEL_CHUNK_FILES]
            for i in range(0, len(python_files), self.PARALLEL_CHUNK_FILES)
        ]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for violations, internal_errors in pool.map(job.lint, chunks):
                self.result.violations.extend(violations)
                self.result.internal_errors.extend(internal_errors)

    def _should_run_rule(self, rule_id: str) -> bool:
        """Check if a rule should run based on filter."""
        if self.rules_filter is None:
            # Default sweep: opt-in audit rules only run when named explicitly.
            return rule_id not in self.OPT_IN_RULES
        return rule_id in self.rules_filter

    def _is_line_suppressed(self, line: str, rule_id: str) -> bool:
        """Check for inline suppression: # skuel-lint: disable=SKUEL011"""
        if self.ignore_suppressions:
            return False
        return f"# skuel-lint: disable={rule_id}" in line

    def _is_file_suppressed(self, content: str, rule_id: str) -> bool:
        """Check for file-level suppression: # skuel-lint: disable-file=SKUEL011

        Only a REAL `#` comment suppresses. A raw substring test cannot tell a
        comment from string content, and that was not hypothetical: this very
        file documents each rule's escape inside `RULE_DOCS`, which silently
        file-suppressed **18 rules on `scripts/lint_skuel.py`** — the linter was
        blind to most of itself. Proven with an injected `hasattr()`: SKUEL011
        reported nothing before this change and fires after it. Measured cost of
        closing it: zero new violations tree-wide, because the unmasked rules
        were already clean here (#868).

        The substring test stays as a cheap pre-filter, so a file that never
        mentions the escape is never tokenized. Untokenizable files now honour no
        file-level suppression — ruff reports the syntax error anyway, and for a
        suppression mechanism, failing closed is the safe direction.
        """
        if self.ignore_suppressions:
            return False
        marker = f"# skuel-lint: disable-file={rule_id}"
        if marker not in content:
            return False
        return any(marker in comment for comment in self._comment_lines(content).values())

    def _find_suppression_markers(
        self, file_path: Path
    ) -> tuple[list[SuppressionComment], list[HiddenSuppressionMarker]]:
        """
        Find every `# skuel-lint: disable[-file]=SKUELXXX` marker in a file, split
        into genuine comments and hidden (in-string) line-level markers.

        Uses tokenize so only real COMMENT tokens become `SuppressionComment`s —
        suppression examples inside string literals / docstrings (linter tests,
        rule docs) are never counted as suppressions. A line-level marker on a
        line that no COMMENT token carries is returned separately as a
        `HiddenSuppressionMarker`, because `_is_line_suppressed` honours it all
        the same and the audit must be able to tell whether it silenced anything.
        Inert by construction, so never returned: file-level markers inside
        strings, and a line-level one for a rule the file already file-suppresses
        (the checker returns before it reads any line).
        Returns ([], []) on unreadable or syntactically untokenizable files.
        """
        try:
            content = file_path.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            return [], []
        # Cheap pre-filter: tokenizing every file would dominate the audit cost.
        if "skuel-lint:" not in content:
            return [], []

        rel_path = file_path.relative_to(self.root_dir)
        comments: list[SuppressionComment] = []
        try:
            tokens = tokenize.generate_tokens(io.StringIO(content).readline)
            for tok in tokens:
                if tok.type != tokenize.COMMENT:
                    continue
                comments.extend(
                    SuppressionComment(
                        file_path=rel_path,
                        line_number=tok.start[0],
                        rule_id=match.group("rule"),
                        file_level=bool(match.group("filelevel")),
                        line_content=tok.line.strip(),
                    )
                    for match in self._SUPPRESSION_COMMENT_RE.finditer(tok.string)
                )
        except tokenize.TokenError, IndentationError, SyntaxError:
            return [], []

        # Hidden markers: the same regex over the raw lines, minus every
        # (line, rule) a genuine comment already accounts for. Same `split("\n")`
        # numbering the checkers read `lines[lineno - 1]` by. A rule the file
        # already file-suppresses is skipped outright: every checker runs
        # `_is_file_suppressed` before it reads a single line, so an in-string
        # line marker for that rule is inert by construction — the genuine
        # file-level comment is the suppressor, and it is audited (Kody, #1275).
        seen = {(c.line_number, c.rule_id) for c in comments if not c.file_level}
        file_suppressed: dict[str, bool] = {}
        hidden: list[HiddenSuppressionMarker] = []
        for line_number, line in enumerate(content.split("\n"), start=1):
            if "skuel-lint:" not in line:
                continue
            for match in self._SUPPRESSION_COMMENT_RE.finditer(line):
                if match.group("filelevel"):
                    continue
                rule_id = match.group("rule")
                key = (line_number, rule_id)
                if key in seen:
                    continue
                seen.add(key)
                if rule_id not in file_suppressed:
                    file_suppressed[rule_id] = self._is_file_suppressed(content, rule_id)
                if file_suppressed[rule_id]:
                    continue
                hidden.append(
                    HiddenSuppressionMarker(
                        file_path=rel_path,
                        line_number=line_number,
                        rule_id=rule_id,
                        line_content=line.strip(),
                    )
                )
        return comments, hidden

    def _audit_suppressions(self, python_files: list[Path]) -> None:
        """
        SKUEL026: flag suppression comments that suppress nothing.

        For every file containing suppression comments, shadow-lint that file
        with suppressions ignored and only the named rules enabled. A comment is
        USED iff its rule fires in the shadow run (at its line for line-level /
        anywhere in the file for file-level) AND is absent from the main run —
        i.e. the comment actually suppressed something. A rule that fires in
        BOTH runs was not suppressed (non-suppressible rule, malformed comment),
        so the comment is flagged alongside the visible violation.

        Line matching is span-aware: a checker reads the suppression off the
        exact line it reports (`lines[lineno - 1]`) OR, for multi-line header
        constructs, off any line in the violation's ``suppression_span``
        (SKUEL005 def signatures, SKUEL017 except clauses). The Violation
        carries that span, so checker and audit honor the SAME set of lines.

        The reverse audit rides the same shadow run: a HIDDEN marker (in a string
        or docstring, so no comment token — see `HiddenSuppressionMarker`) gets
        the identical used-test, and one that IS silencing a rule is reported as
        SKUEL026 at its line, because an exemption the audit cannot see is the
        one kind it exists to remove. One that silences nothing stays silent —
        it is a fixture or a doc example, not a suppression.
        """

        # Snapshot BEFORE any SKUEL026 findings are appended below.
        main_violations = list(self.result.violations)
        main_file_hits = {(str(v.file_path), v.rule_id) for v in main_violations}

        for file_path in python_files:
            comments, hidden = self._find_suppression_markers(file_path)
            if not comments and not hidden:
                continue
            named_rules = {c.rule_id for c in comments} | {h.rule_id for h in hidden}

            shadow = SkuelLinter(
                self.root_dir,
                rules_filter=sorted(named_rules),
                ignore_suppressions=True,
            )
            shadow._lint_file(file_path)
            shadow_violations = shadow.result.violations
            fired_rules = {v.rule_id for v in shadow_violations}

            # The suppression-honored baseline: violations that SURVIVE with the
            # comment's strict-substring semantics applied. For rules the main
            # sweep ran, that IS `main_violations`. But an OPT_IN_RULES member
            # (e.g. SKUEL029) never ran in the main sweep, so a MALFORMED comment
            # there (loosely discovered but not strictly matched by
            # `_is_line_suppressed`) has no main violation to compare against and
            # would be wrongly credited as used. Reconstruct the honored baseline
            # for those rules with a suppression-respecting shadow lint so a
            # comment that does not actually suppress is still flagged (Codex P2
            # on #679; the `suppressible`-only guard sufficed only while SKUEL029
            # was non-suppressible — #678).
            opt_in_rules = sorted(r for r in named_rules if not self._should_run_rule(r))
            honored_violations: list[Violation] = []
            if opt_in_rules:
                honored = SkuelLinter(
                    self.root_dir,
                    rules_filter=opt_in_rules,
                    ignore_suppressions=False,
                )
                honored._lint_file(file_path)
                honored_violations = honored.result.violations
            # `main_violations` is the global snapshot; `honored_violations` is
            # this file only. Narrowed once to this file for every line-level
            # used-test below (genuine comments and hidden markers alike).
            rel_str = str(file_path.relative_to(self.root_dir))
            baseline_violations = [
                v for v in main_violations + honored_violations if str(v.file_path) == rel_str
            ]
            baseline_file_hits = main_file_hits | {
                (str(v.file_path), v.rule_id) for v in honored_violations
            }

            for comment in comments:
                fired = (
                    comment.rule_id in fired_rules
                    if comment.file_level
                    else self._fires_at_line(
                        shadow_violations, comment.rule_id, comment.line_number
                    )
                )
                # Only a SUPPRESSIBLE rule can earn "used" credit: for any other
                # rule the comment is inert by construction. Combined with the
                # honored baseline above, this flags both non-suppressible-rule
                # comments and malformed comments for opt-in suppressible rules.
                suppressible = comment.rule_id in self.SUPPRESSIBLE_RULES
                if comment.file_level:
                    comment.used = (
                        suppressible
                        and fired
                        and (rel_str, comment.rule_id) not in baseline_file_hits
                    )
                else:
                    hit_in_baseline = self._fires_at_line(
                        baseline_violations, comment.rule_id, comment.line_number
                    )
                    comment.used = suppressible and fired and not hit_in_baseline
                self.result.suppressions.append(comment)
                if comment.used:
                    continue

                scope = "in this file" if comment.file_level else "at this line"
                if comment.rule_id not in RULE_DOCS:
                    why = f"'{comment.rule_id}' is not a SKUEL rule (typo?)"
                elif comment.rule_id not in self.SUPPRESSIBLE_RULES:
                    why = f"{comment.rule_id} does not support inline suppression"
                elif fired:
                    why = (
                        f"{comment.rule_id} fires {scope} but was not suppressed "
                        f"(malformed comment? the checkers match the exact substring)"
                    )
                else:
                    why = f"{comment.rule_id} would not fire {scope}"
                self.result.violations.append(
                    Violation(
                        file_path=comment.file_path,
                        line_number=comment.line_number,
                        column=0,
                        severity=Severity.WARNING,
                        rule_id="SKUEL026",
                        message=f"Suppression comment suppresses nothing — {why}",
                        suggestion=(
                            "Delete the comment (git history keeps the reason). If it "
                            "was meant to suppress a real violation, the checkers match "
                            "the exact substring '# skuel-lint: disable[-file]=SKUELXXX' "
                            "on the flagged line."
                        ),
                        line_content=comment.line_content,
                    )
                )

            # Reverse audit: a hidden marker is "used" under exactly the test a
            # genuine line-level comment gets. Used means it silenced a rule that
            # would otherwise have fired here, invisibly — report it. Not used
            # means it is text (a fixture, a doc example) — nothing to say.
            for marker in hidden:
                if marker.rule_id not in self.SUPPRESSIBLE_RULES:
                    continue
                if not self._fires_at_line(shadow_violations, marker.rule_id, marker.line_number):
                    continue
                if self._fires_at_line(baseline_violations, marker.rule_id, marker.line_number):
                    continue
                self.result.violations.append(
                    Violation(
                        file_path=marker.file_path,
                        line_number=marker.line_number,
                        column=0,
                        severity=Severity.WARNING,
                        rule_id="SKUEL026",
                        message=(
                            f"Suppression marker inside a string/docstring silences "
                            f"{marker.rule_id} here but is invisible to the audit — move it "
                            f"to a real `#` comment (or a file-level comment for a "
                            f"multi-line docstring)."
                        ),
                        suggestion=(
                            "A marker inside string content is honoured by the checker's "
                            "substring test but is not a comment: it is never counted, "
                            "never credited as used, and cannot be found by the audit "
                            "once the violation it hides goes away. Put it in a real "
                            "comment so SKUEL026 can see it."
                        ),
                        line_content=marker.line_content,
                    )
                )

    def _find_python_files(self) -> list[Path]:
        """Find all Python files to lint.

        The exclusion set (`EXCLUDED_PATH_PREFIXES` + the shared
        `quality_discovery.EXCLUDED_DIR_NAMES`) governs every selection path —
        the sweep, `--changed`/`--staged`, and an explicit file target — so how a
        file was named never decides whether it is linted.
        """
        # Git-aware mode: use pre-resolved changed files
        if self.changed_files is not None:
            return [f for f in self.changed_files if not self._is_excluded(f)]

        python_files = []

        # Determine search path
        if self.target_path:
            search_root = self.root_dir / self.target_path
            if not search_root.exists():
                raise FileNotFoundError(f"Path not found: {search_root}")
            if search_root.is_file():
                if search_root.suffix != ".py":
                    return []
                if self._is_excluded(search_root):
                    # A zero must never be silent (the --changed "No changed
                    # Python files" precedent). stderr keeps --json parseable.
                    print(
                        f"Skipped {search_root.relative_to(self.root_dir).as_posix()}: "
                        f"it lies in the linter's excluded scope, which governs an "
                        f"explicit file target exactly as it governs a sweep — "
                        f"EXCLUDED_PATH_PREFIXES={self.EXCLUDED_PATH_PREFIXES!r} "
                        f"plus the shared quality_discovery.EXCLUDED_DIR_NAMES.",
                        file=sys.stderr,
                    )
                    return []
                return [search_root]
        else:
            search_root = self.root_dir

        # Pruned walk, then the full exclusion test per file: the walk never
        # enters an excluded directory (so .venv's thousands of .py files are
        # never listed), and `_is_excluded` still applies the root-relative
        # prefix half. Sorted so the report and `--json` order never depend on
        # directory-listing order.
        for py_file in sorted(walk_python_files(search_root)):
            if self._is_excluded(py_file):
                continue

            python_files.append(py_file)

        return python_files

    # Stands in for a rule id in ``LintResult.internal_errors`` when the file
    # itself could not be read — no checker ran, so no rule can be named.
    READ_FAILURE_ID: ClassVar[str] = "<read>"

    def _lint_file(self, file_path: Path) -> None:
        """Lint a single file, isolating each rule's failure to that rule.

        Every checker runs in its own ``try``. A rule that raises is recorded in
        ``result.internal_errors`` as (file, rule id, exception) and the remaining
        rules still run on the file; the run then exits 2 (``LintResult.exit_code``),
        so a crashed rule can never read as a clean file. An unreadable file is
        recorded the same way under ``READ_FAILURE_ID``.
        """
        rel_path = file_path.relative_to(self.root_dir)
        try:
            content = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            self._record_internal_error(rel_path, self.READ_FAILURE_ID, e)
            return
        lines = content.split("\n")
        is_test = self._is_test_file(file_path)
        is_service = "/services/" in str(file_path) and file_path.suffix == ".py"
        # SKUEL001 (APOC), SKUEL021 (raw Cypher), and SKUEL022 (import direction)
        # all enforce the ADR-044 hexagonal boundary. Cypher of any kind is authored
        # only BELOW the boundary (adapters/persistence/neo4j/); everything above it
        # orchestrates and calls backend methods. For SKUEL001/021 "above" is now the
        # whole above-boundary surface: core/ (grew here once the last leaks in
        # core/utils — connection_fetcher, PR #75 — and core/models — search_request,
        # PR #78 — were relocated) PLUS the inbound/presentation layers, which are
        # above the boundary for the same reason core/ is: routes orchestrate and UI
        # renders; neither authors queries. Extending them there mirrors SKUEL027,
        # the ui/ sibling SKUEL022 grew for the import-direction rule.
        # Both checkers are AST-based and skip docstring / bare-string example
        # blocks, so the legitimate Cypher examples in core/utils docstrings
        # (processor_functions, neo4j_mapper, ...) do not trip them.
        # SKUEL022 stays core/-only — ui/ has its own sibling rule (SKUEL027), and
        # adapters/inbound/ importing adapters/ is the composition it exists to do.
        # Other service-only rules (SKUEL002/004/005) stay on is_service;
        # SKUEL007/013/014 share the inbound/presentation scope (see below).
        path_str = str(file_path)
        is_core = "/core/" in path_str and file_path.suffix == ".py"
        is_ui = "/ui/" in path_str and file_path.suffix == ".py"
        is_persistence = "/adapters/persistence/" in path_str
        # Routes (adapters/inbound/) + renderers (ui/). Single-sourced as a class
        # constant so the test harness's scope mirror cannot drift from this gate.
        is_inbound_layer = rel_path.as_posix().startswith(self.INBOUND_LAYER_PREFIXES)
        # is_service is a strict subset of is_core today (no /services/ tree lives
        # outside core/), but keep it in the OR so a future non-core service dir
        # still gets the boundary rules.
        is_above_boundary = is_core or is_service or is_inbound_layer

        # Shared parse: every AST rule reads the SAME tree, parsed once per
        # file (previously each rule re-parsed independently — ~7 parses/file
        # dominated full-scan time). None = syntax error → AST rules skip.
        tree: ast.Module | None = None
        if not is_test and any(self._should_run_rule(r) for r in self.AST_RULE_IDS):
            try:
                tree = ast.parse(content)
            except SyntaxError:
                tree = None

        text_args = (file_path, rel_path, content, lines)
        ast_args = (file_path, rel_path, content, lines, tree)

        # Graph-vocabulary rule: persistence Cypher may only name labels and
        # relationship types the enum registry knows (migrations excepted —
        # renaming away from a retired name requires naming it).
        runs_skuel030 = (
            is_persistence
            and not is_test
            and not rel_path.as_posix().startswith(self.SKUEL030_EXCLUDED_PREFIXES)
        )
        # Boundary rules (ADR-044): no APOC, no raw Cypher anywhere above the
        # boundary — core/, any /services/ path, and the inbound/presentation layers.
        runs_boundary = is_above_boundary and not is_test
        # Docstring-discipline rule: above the boundary a docstring states
        # intent. Scope is SERVICE_DOCSTRING_STYLE.md's own table, so this is
        # NOT `is_above_boundary` — core/utils/ sits above the boundary and is
        # explicitly allowed Cypher in docstrings by that same table.
        runs_skuel033 = not is_test and rel_path.as_posix().startswith(
            self.DOCSTRING_INTENT_ONLY_TREES
        )
        # Import-direction (ADR-044) and type-direction rules: all of core/, not
        # just services.
        runs_core = is_core and not is_test
        runs_service = is_service and not is_test
        # Inbound/presentation layers (routes, UI renderers) — raw
        # relationship-type / entity-type / error strings creep in here too, so
        # SKUEL007, SKUEL013, and SKUEL014 run on these layers in addition to
        # services.
        runs_service_or_inbound = (is_service or is_inbound_layer) and not is_test
        # The route layer alone: adapters/inbound/, where handlers are defined and
        # bound. ui/ is presentation and has neither handlers nor a Request import.
        runs_route_layer = rel_path.as_posix().startswith(self.ROUTE_LAYER_PREFIX) and not is_test
        runs_skuel037 = not is_test and rel_path.as_posix().startswith(self.NOT_FOUND_SHAPE_TREES)

        # The dispatch table — (rule id, gate, checker, args) in run order. Each
        # row runs in its own ``try`` below, so one crashing rule costs exactly
        # one rule on this file, never the file.
        dispatch: list[tuple[str, bool, Callable[..., None], tuple[object, ...]]] = [
            ("SKUEL003", True, self._check_is_err_usage, text_args),
            ("SKUEL009", not is_test, self._check_tuple_defaults, text_args),
            ("SKUEL010", not is_test, self._check_nested_tuple_defaults, text_args),
            ("SKUEL011", not is_test, self._check_hasattr_usage, text_args),
            ("SKUEL012", not is_test, self._check_lambda_usage, text_args),
            ("SKUEL015", not is_test, self._check_print_statements, text_args),
            ("SKUEL016", not is_test, self._check_poetry_references, text_args),
            ("SKUEL031", not is_test, self._check_pip_references, text_args),
            ("SKUEL017", not is_test, self._check_broad_exception_catches, ast_args),
            ("SKUEL018", not is_test, self._check_rich_only_field_access, text_args),
            ("SKUEL019", not is_test, self._check_credential_env_reads, text_args),
            ("SKUEL020", not is_test, self._check_request_annotation, ast_args),
            ("SKUEL024", not is_test, self._check_cls_kwargs_collision, ast_args),
            ("SKUEL025", not is_test, self._check_deleted_activity_update_payloads, ast_args),
            ("SKUEL028", not is_test, self._check_result_fail_expect_error, ast_args),
            # Never-sniff (ADR-013): tests are out of scope because asserting on
            # uid content is how a UID GENERATOR is tested — see the rule doc.
            ("SKUEL034", not is_test, self._check_uid_substring_sniff, ast_args),
            ("SKUEL030", runs_skuel030, self._check_cypher_vocabulary, ast_args),
            # INFO rule — always runs, for visibility.
            ("SKUEL006", True, self._check_todo_comments, text_args),
            # Opt-in audit rules (OPT_IN_RULES — skipped by default sweeps).
            ("SKUEL029", not is_test, self._check_async_without_await, ast_args),
            ("SKUEL001", runs_boundary, self._check_apoc_in_services, ast_args),
            ("SKUEL021", runs_boundary, self._check_raw_cypher_in_services, ast_args),
            ("SKUEL033", runs_skuel033, self._check_docstring_cypher, ast_args),
            ("SKUEL022", runs_core, self._check_core_imports_adapter, ast_args),
            # SKUEL022's sibling for the ui/ layer: ui/ renders what routes hand
            # it — no runtime adapters imports.
            ("SKUEL027", is_ui and not is_test, self._check_ui_imports_adapter, ast_args),
            # The other end of the same seam (ADR-058): core/ must not reach
            # outward into ui/ either. adapters/inbound/ is deliberately out of
            # scope: composing UI is what a route is for.
            ("SKUEL032", runs_core, self._check_core_imports_ui, ast_args),
            # Static type-direction rule (ADR-044) — closes the TYPE_CHECKING
            # exemption gap left open by SKUEL022. Three sub-checks, three rows:
            # the STRENGTH check sits deliberately outside the adapter check's
            # `"adapters" not in content` pre-filter (a class typing self.backend
            # as Any usually never mentions adapters at all); the INHERITED check
            # catches the backend nobody wrote down — a `Base*[Any, ...]` (or bare
            # `Base*`) parameterisation, invisible to both other checks because
            # the class neither assigns nor declares it.
            ("SKUEL023", runs_core, self._check_adapter_type_annotations, ast_args),
            ("SKUEL023", runs_core, self._check_backend_annotation_strength, ast_args),
            ("SKUEL023", runs_core, self._check_inherited_backend_generic, ast_args),
            ("SKUEL002", runs_service, self._check_semantic_type_strings, ast_args),
            ("SKUEL005", runs_service, self._check_result_return_types, ast_args),
            ("SKUEL007", runs_service_or_inbound, self._check_string_result_fail, text_args),
            ("SKUEL013", runs_service_or_inbound, self._check_relationship_name_strings, ast_args),
            ("SKUEL014", runs_service_or_inbound, self._check_entity_type_strings, ast_args),
            # Route-layer hygiene — adapters/inbound/ only (handlers live there).
            ("SKUEL035", runs_route_layer, self._check_request_import_source, ast_args),
            ("SKUEL036", runs_route_layer, self._check_role_gated_reauth, ast_args),
            # Error-shape rule — every tree that builds a client-readable error.
            ("SKUEL037", runs_skuel037, self._check_not_found_resource_shape, ast_args),
            # DTZ's blind spot — the same trees as DTZ in pyproject.toml: all but tests.
            ("SKUEL038", not is_test, self._check_uncalled_clock_reads, ast_args),
            (
                "SKUEL008",
                is_persistence,
                self._check_backend_wrappers,
                (file_path, rel_path, content),
            ),
        ]
        for rule_id, gate, checker, args in dispatch:
            if not gate or not self._should_run_rule(rule_id):
                continue
            try:
                checker(*args)
            except Exception as e:  # safety-net: a rule bug is recorded and fails the run
                self._record_internal_error(rel_path, rule_id, e)

    def _record_internal_error(self, rel_path: Path, rule_id: str, exc: BaseException) -> None:
        """Record a crash for the report to print and the exit code to fail on."""
        self.result.internal_errors.append((rel_path, rule_id, f"{type(exc).__name__}: {exc}"))

    # =========================================================================
    # CRITICAL RULES
    # =========================================================================

    def _check_apoc_in_services(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL001 [CRITICAL]: No APOC authored above the boundary.

        APOC is a Neo4j server-side procedure namespace invoked via ``CALL apoc...``
        inside Cypher — it belongs to the adapter, not to anything above the boundary
        (ADR-044); domain code uses pure Cypher (the ``query/cypher/`` ``build_*``
        functions). Shares SKUEL021's
        gate: core/, any /services/ path, and the inbound/presentation layers
        (``adapters/inbound/``, ``ui/``). Like SKUEL021, this is AST-based: APOC only
        matters when it appears in a *used* string literal (the Cypher a service would
        hand to the driver, incl. f-string parts). Inert bare-string statements —
        docstrings AND mid-body ``USAGE EXAMPLES`` blocks — are skipped by node
        identity, and comments (full-line AND inline) are not string nodes at all, so
        an APOC name in documentation/prose (e.g. explaining *why* APOC is banned)
        never trips this rule. CRITICAL and intentionally unsuppressable.

        **Namespace-matched, not a curated procedure list.** This used to enumerate
        nine prefixes, which meant anything outside them — ``apoc.convert.*``,
        ``apoc.coll.*``, ``apoc.text.*``, ``apoc.periodic.*``, and every APOC release's
        new additions — passed silently. The invariant is "no APOC above the boundary",
        so the matcher is the namespace itself; a selective list can only ever be a
        lagging approximation of it. Measured before the change: **zero** used string
        constants containing ``apoc.`` anywhere in scope, so nothing legitimate is
        caught by widening. Note ``apoc.meta.*`` is NOT an exception here — that
        allowance is the Neo4j *server* plugin allowlist
        (``dbms_security_procedures_allowlist``), exercised only by
        ``tests/integration/test_apoc_canary.py``, which this rule skips as a test file.

        **Invocation, not mention.** A bare namespace match would flag prose that
        merely *names* a procedure — ``logger.warning("apoc.convert.fromJsonMap is
        unavailable")`` — and this rule is CRITICAL and unsuppressable, so a false
        positive is unfixable except by rewording the string. Cypher only ever
        *invokes* APOC two ways: ``CALL apoc.x.y(...)`` (procedure) or bare
        ``apoc.x.y(...)`` in a RETURN/WHERE (function). Both are anchored — a
        preceding ``CALL`` or a following ``(`` — and requiring one of those is the
        same paren/sigil discipline that keeps SKUEL021's CYPHER_MARKERS off prose.

        Anchoring alone, though, misses a query assembled across constants:
        ``proc = "apoc.path.subgraphAll"`` then ``q = f"CALL {proc}(n)"``. The
        ``CALL`` and the ``(`` live in a different AST node than the name, so neither
        anchor is present on the node that carries it — and SKUEL021 does not cover
        it either, since ``CALL apoc.`` is not a CYPHER_MARKER. Hence the third form:
        a used string whose *entire* value is a dotted apoc path. Prose cannot take
        that shape (it has other words in it), so the discrimination holds in both
        directions. What remains genuinely undetectable by any string rule is a split
        that puts no apoc text in any single literal (``"CALL " + proc`` where ``proc``
        arrives from elsewhere) — out of reach of static string matching, not an
        oversight.
        """
        # 1: `CALL apoc.x.y` — procedure invocation; the paren may be interpolated,
        #    which is why the CALL branch exists rather than requiring a paren alone
        #    (f"CALL apoc.periodic.iterate{args}").
        # 2: `apoc.x.y(` — function invocation inside a RETURN/WHERE.
        # 3: the whole string IS the dotted path — a name assembled into a query
        #    elsewhere. Prose never fullmatches.
        # Each branch captures the path so the message names what it found.
        #
        # Case-SENSITIVE, and `\b` before CALL. Both are load-bearing against English
        # prose, and each kills a different case: without the uppercase requirement
        # "Please call apoc.convert.fromJsonMap during diagnosis" reads as a CALL
        # invocation, and without the word boundary the "call" inside "Recall
        # apoc.meta.stats" does. Neither is a false positive this rule can afford —
        # SKUEL001 is CRITICAL and unsuppressable, so the only remedy would be
        # rewording the string. Nothing real is lost: Cypher in this tree is written
        # uppercase (the same assumption cypher_vocabulary's clause list makes), and Neo4j
        # procedure names are themselves case-sensitive lowercase — `APOC.meta.data`
        # does not resolve on the server, so it is not a query worth catching.
        apoc_pattern = re.compile(
            r"\bCALL\s+(apoc(?:\.[A-Za-z_][A-Za-z0-9_]*)+)"
            r"|(\bapoc(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*\("
            r"|^\s*(apoc(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*$"
        )

        if tree is None:
            return

        inert_ids = self._inert_ids_for(tree)
        reported_lines: set[int] = set()

        for node in self._nodes(tree, ast.Constant):
            if not isinstance(node.value, str):
                continue
            if id(node) in inert_ids:
                continue
            apoc_match = apoc_pattern.search(node.value)
            if apoc_match is None:
                continue
            # Exactly one branch participates per match.
            apoc_proc = apoc_match.group(1) or apoc_match.group(2) or apoc_match.group(3)

            line_num = node.lineno
            if line_num in reported_lines:
                continue
            reported_lines.add(line_num)
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=node.col_offset,
                    severity=Severity.CRITICAL,
                    rule_id="SKUEL001",
                    message=f"APOC procedure '{apoc_proc}' authored above the boundary",
                    suggestion=(
                        "Move this query onto the domain backend and call a named "
                        "backend method — code above the boundary may not author "
                        "Cypher or APOC"
                    ),
                    line_content=line.strip(),
                )
            )

    # --- SKUEL021 detection: two anchors, one rule -------------------------
    #
    # Anchor 1 (CYPHER_MARKERS) — substring, matched ANYWHERE in the literal.
    # Because position carries no signal here, each marker must earn its keep
    # from shape alone: a paren or sigil that essentially never follows the
    # keyword in prose. That constraint is also this anchor's ceiling — whole
    # statement families have no paren/sigil to hang a substring on, so for
    # years the rule was structurally blind to `RETURN`-only queries,
    # `SHOW INDEXES`, `PROFILE`/`EXPLAIN`, and statements led by `DELETE`,
    # `DETACH DELETE`, `SET`, `REMOVE` or `LOAD CSV`. A real leak sat inside
    # that blind spot: `session.run("RETURN 1 as ping")` lived in core/ with no
    # suppression comment and never once tripped the rule.
    #
    # This anchor is NOT comment-masked, and anchor 2 is — a deliberate
    # asymmetry, decided rather than inherited. Masking here would be defensible
    # on the merits (a commented-out `MATCH (` cannot execute, which is the
    # reasoning that already exempts docstrings), but it is the wrong trade for
    # THIS anchor. Anchor 2 matches at one position and masking only ever moves
    # that position past a planner hint; anchor 1 matches anywhere in every
    # string in core/ + adapters/inbound/ + ui/, so masking it can only ever
    # REMOVE detections — and a silent miss is the exact failure SKUEL021 exists
    # to prevent, on an ERROR rule guarding a hexagonal boundary. Over-reporting
    # a commented-out query is suppressible; under-reporting a live one is not
    # noticeable. Measured across all three trees when the anchors were
    # consolidated: masking would have changed zero verdicts (40 non-inert
    # constants there contain `//` or `/*`; none of their verdicts move), so
    # there is no live cost to leaving it unmasked and no live problem to fix.
    # `TestSKUEL021AnchorMaskingAsymmetry` pins it so it stays a decision.
    CYPHER_MARKERS: ClassVar[tuple[str, ...]] = (
        "MATCH (",
        "MERGE (",
        "OPTIONAL MATCH (",
        "OPTIONAL MATCH path",
        "CREATE (",
        "UNWIND $",
        "CALL db.",
    )

    @staticmethod
    def _flatten_concat(root: ast.BinOp) -> tuple[list[ast.expr], list[ast.BinOp]]:
        """Spine operands and nested ``+`` BinOps of a concatenation chain.

        Walks only the ``Add`` spine — never into an operand's own expression —
        so a string literal buried in an interpolated call argument is not
        mistaken for part of the query being concatenated.
        """
        leaves: list[ast.expr] = []
        nested: list[ast.BinOp] = []

        def visit(node: ast.expr) -> None:
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                if node is not root:
                    nested.append(node)
                visit(node.left)
                visit(node.right)
            else:
                leaves.append(node)

        visit(root)
        return leaves, nested

    @staticmethod
    def _render_parts(leaves: list[ast.expr]) -> str:
        """Flatten concat operands to text, non-literals replaced by the sentinel."""
        return "".join(
            leaf.value
            if isinstance(leaf, ast.Constant) and isinstance(leaf.value, str)
            else render_fstring(leaf)
            if isinstance(leaf, ast.JoinedStr)
            else INTERPOLATION_SENTINEL
            for leaf in leaves
        )

    @staticmethod
    def _literal_pieces(leaves: list[ast.expr]) -> list[str]:
        """The literal texts inside ``leaves`` that the per-piece pass will see.

        Exactly the strings a whole-composite report would duplicate — no more.
        Deliberately does NOT descend into an operand's own expression: a literal
        passed as a call argument is its own detection, not a piece of the query
        being assembled around it.
        """
        pieces: list[str] = []
        for leaf in leaves:
            if isinstance(leaf, ast.Constant) and isinstance(leaf.value, str):
                pieces.append(leaf.value)
            elif isinstance(leaf, ast.JoinedStr):
                pieces.extend(
                    part.value
                    for part in leaf.values
                    if isinstance(part, ast.Constant) and isinstance(part.value, str)
                )
        return pieces

    # Anchor 2 — clause keywords that may BEGIN a Cypher statement, matched only
    # at the head of the literal. Position is the signal, so it needs no
    # paren/sigil and the families anchor 1 cannot see stop being invisible.
    #
    # Both the clause list and the matcher live in `cypher_vocabulary`, applied
    # below through `leading_cypher_clause`. SKUEL030 and CYP011 ask the identical
    # question of `adapters/persistence/` and `.cypher` files; three rules, one
    # answer. See that module's `CYPHER_LEADING_CLAUSES` block for the full
    # reasoning — why head position + UPPERCASE + a following operand are each
    # load-bearing against prose, why lowercase Cypher is a deliberate known
    # limit, why the list is derived rather than pruned to "clauses that can carry
    # vocabulary", and why admin/security DDL (GRANT, REVOKE, DENY, ALTER) is
    # deliberately absent from it.
    #
    # This rule had its own copy of both for one release (#829). They had drifted
    # in five behaviours by the time they were merged, every one of them making
    # THIS copy the narrower gate. The lesson is in that module's block; what
    # belongs here is the consequence: there is no SKUEL021-specific clause list
    # to tune. A clause that should open a statement is added there, once.
    @classmethod
    def iter_authored_cypher(
        cls, tree: ast.AST, inert_ids: set[int], node_index: NodeIndex | None = None
    ) -> list[tuple[ast.expr, str]]:
        """Every string in ``tree`` that reads as authored Cypher, as (node, marker).

        THE single traversal behind SKUEL021. ``tests/unit/test_core_utils_boundary.py``
        calls it too, so the boundary guard cannot drift from the rule it derives
        from — sharing only the predicate was not enough, and the two disagreed
        on f-strings until they shared the walk as well (Codex, PR #829).

        Composite strings are judged as a WHOLE, never as the fragments
        ``ast.walk`` hands out. ``f"RETURN {v}"`` and ``"RETURN " + v`` each tear
        into a leading piece with no operand left to anchor on, while
        ``f"cascade {mode} DETACH DELETE (...)"`` tears into a trailing piece
        that FALSELY leads with a clause keyword. Rendering the whole — with
        interpolations replaced by a sentinel — is right in both directions.

        ``node_index`` is the per-file index the linter memoizes
        (`_node_index_for`), passed in like ``inert_ids`` so this shares the
        file's one walk; a caller without one (the boundary test) gets a fresh
        build here.
        """
        if node_index is None:
            node_index = cls._build_node_index(tree)
        fstring_parts = fstring_part_ids(cls._nodes_of(node_index, ast.JoinedStr))
        composite_leaves: set[int] = set()
        nested_concats: set[int] = set()
        concat_roots: list[tuple[ast.BinOp, list[ast.expr]]] = []

        # Pass 1: resolve concatenation chains to their outermost root, so a
        # nested `+` never re-reports the text its root already covers.
        for binop in cls._nodes_of(node_index, ast.BinOp):
            if not isinstance(binop.op, ast.Add):
                continue
            if id(binop) in nested_concats:
                continue
            leaves, nested = cls._flatten_concat(binop)
            if not any(
                (isinstance(leaf, ast.Constant) and isinstance(leaf.value, str))
                or isinstance(leaf, ast.JoinedStr)
                for leaf in leaves
            ):
                continue
            nested_concats.update(id(n) for n in nested)
            composite_leaves.update(
                id(leaf) for leaf in leaves if isinstance(leaf, ast.Constant | ast.JoinedStr)
            )
            concat_roots.append((binop, leaves))

        found: list[tuple[ast.expr, str]] = []

        def take_whole(node: ast.expr, leaves: list[ast.expr]) -> None:
            # Skip only what the per-piece pass ACTUALLY reports — a piece that
            # matched — never merely "the rendered whole matched". Those differ:
            # `"MATCH " + "(n) RETURN n"` renders to a marker that no single
            # piece contains, because two literal operands concatenate with
            # nothing between them. (An f-string cannot hit this: the parser
            # never leaves two adjacent Constant parts, so its pieces really are
            # sentinel-separated. Concatenation broke that invariant when it was
            # added — Codex, PR #829.)
            pieces = cls._literal_pieces(leaves)
            if any(m in piece for piece in pieces for m in cls.CYPHER_MARKERS):
                return
            rendered = cls._render_parts(leaves)
            marker = next(
                (m for m in cls.CYPHER_MARKERS if m in rendered), None
            ) or leading_cypher_clause(rendered)
            if marker is not None:
                found.append((node, marker))

        for root, leaves in concat_roots:
            take_whole(root, leaves)

        # A torn piece of some whole — an f-string part or a concatenation leaf —
        # never gets the head anchor on its own; its whole already did.
        torn_pieces = fstring_parts | composite_leaves

        for node in cls._nodes_of(node_index, ast.JoinedStr, ast.Constant):
            if isinstance(node, ast.JoinedStr):
                if id(node) not in composite_leaves:
                    take_whole(node, [node])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in inert_ids:
                    continue
                # Anywhere-markers keep their per-piece granularity (and line
                # numbers); the head anchor only ever runs on a whole.
                marker = next((m for m in cls.CYPHER_MARKERS if m in node.value), None)
                if marker is None and id(node) not in torn_pieces:
                    marker = leading_cypher_clause(node.value)
                if marker is not None:
                    found.append((node, marker))

        return found

    @staticmethod
    def _inert_string_constant_ids(node_index: NodeIndex) -> set[int]:
        """``id()``s of string Constants that are inert bare-expression statements.

        Module / class / function docstrings AND mid-body ``USAGE EXAMPLES`` blocks
        are bare string statements — never assigned, passed, or executed — and may
        legitimately quote Cypher. They are skipped by node identity so the
        raw-Cypher check fires only on Cypher that is actually *used* (assigned,
        passed, returned, interpolated). Mirrors the proven technique in
        ``tests/test_core_utils_boundary.py``.
        """
        inert: set[int] = set()
        for node in SkuelLinter._nodes_of(node_index, ast.Expr):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                inert.add(id(node.value))
        return inert

    @staticmethod
    def _fires_at_line(violations: list[Violation], rule_id: str, line: int) -> bool:
        """True if any violation of ``rule_id`` covers ``line`` — where "covers"
        means the exact reported line, or any line of the violation's
        ``suppression_span`` for multi-line header constructs."""
        for v in violations:
            if v.rule_id != rule_id:
                continue
            start, end = v.suppression_span or (v.line_number, v.line_number)
            if start <= line <= end:
                return True
        return False

    def _comment_lines(self, content: str) -> dict[int, str]:
        """1-based line number -> the REAL `#` comment token text on that line.

        Needed wherever a suppression is honoured over a multi-line span. A raw
        line scan cannot tell a comment from string content, so a docstring whose
        own text contains `# skuel-lint: disable=SKUEL033` would suppress the very
        rule reading it, and SKUEL026 counts only real comment tokens as
        suppressions (Codex P2, #868) — the single-line rules that do read raw
        lines lean on the audit's hidden-marker pass instead. tokenize is the same
        mechanism `_find_suppression_markers` already trusts for that reason;
        this variant takes content in hand rather than a path, so synthetic test
        input goes down the identical route as a real file.

        Empty on untokenizable input: ruff reports the syntax error, and failing
        open here would resurrect the bypass this exists to close.
        """
        if self._comment_lines_memo is not None and self._comment_lines_memo[0] is content:
            return self._comment_lines_memo[1]
        found: dict[int, str] = {}
        if "#" in content:
            try:
                for tok in tokenize.generate_tokens(io.StringIO(content).readline):
                    if tok.type == tokenize.COMMENT:
                        found[tok.start[0]] = tok.string
            except tokenize.TokenError, IndentationError, SyntaxError:
                found = {}
        self._comment_lines_memo = (content, found)
        return found

    def _inert_ids_for(self, tree: ast.AST) -> set[int]:
        """Memoized `_inert_string_constant_ids` — computed once per file over the
        shared node index, read by every string-constant rule (SKUEL001/021 today)."""
        if self._inert_ids_memo is not None and self._inert_ids_memo[0] is tree:
            return self._inert_ids_memo[1]
        ids = self._inert_string_constant_ids(self._node_index_for(tree))
        self._inert_ids_memo = (tree, ids)
        return ids

    # ---- per-file node index ------------------------------------------------
    # ONE ast.walk per file. `_lint_file` parses each file once and hands every
    # AST rule the same tree; the rules read it through `_nodes`, which serves
    # from this index instead of re-walking the whole module per rule (~20
    # walks per file — ~62% of a full scan — before the index).
    #
    # Order is load-bearing, so every entry carries its walk position and a
    # multi-class request is merged on it: `ast.walk` is breadth-first, a
    # parent is met before its children, and `iter_authored_cypher`'s
    # concatenation bookkeeping relies on meeting a `+` root before the `+`
    # nodes nested inside it.

    @staticmethod
    def _build_node_index(tree: ast.AST) -> NodeIndex:
        """Every node under ``tree`` bucketed by exact class, each tagged with its
        position in the one ``ast.walk`` that built the index."""
        index: NodeIndex = {}
        for position, node in enumerate(ast.walk(tree)):
            index.setdefault(type(node), []).append((position, node))
        return index

    def _node_index_for(self, tree: ast.AST) -> NodeIndex:
        """Memoized `_build_node_index` — keyed on the tree OBJECT, exactly like
        `_inert_ids_for`, so every rule run on a file shares its one walk."""
        if self._node_index_memo is not None and self._node_index_memo[0] is tree:
            return self._node_index_memo[1]
        index = self._build_node_index(tree)
        self._node_index_memo = (tree, index)
        return index

    @staticmethod
    def _nodes_of(index: NodeIndex, *node_types: type[_N]) -> list[_N]:
        """The indexed nodes that are instances of any of ``node_types``, in
        ``ast.walk`` order — exactly what
        ``[n for n in ast.walk(tree) if isinstance(n, node_types)]`` yields.

        Buckets are keyed by exact class and matched with ``issubclass``, so an
        abstract request (``ast.stmt``) is served too. A single bucket is
        already in walk order; several are merged on their position tags.
        """
        buckets = [
            entries for node_class, entries in index.items() if issubclass(node_class, node_types)
        ]
        if len(buckets) == 1:
            entries = buckets[0]
        else:
            entries = sorted(itertools.chain.from_iterable(buckets), key=itemgetter(0))
        # The issubclass filter above is what makes every element an `_N`.
        return cast("list[_N]", [node for _position, node in entries])

    def _nodes(self, tree: ast.AST, *node_types: type[_N]) -> list[_N]:
        """`_nodes_of` over the memoized index of ``tree`` — THE accessor every
        AST rule reads the shared tree through."""
        return self._nodes_of(self._node_index_for(tree), *node_types)

    def _check_raw_cypher_in_services(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL021 [ERROR]: No raw Cypher authored above the hexagonal boundary.

        ADR-044 puts the boundary at ``UniversalNeo4jBackend`` /
        ``adapters/persistence/neo4j/``: all Cypher lives below it. Code above the
        boundary — all of ``core/`` plus the inbound/presentation layers
        (``adapters/inbound/``, ``ui/``) — orchestrates and calls backend methods;
        it does not author Cypher. (Note SKUEL001 only bans APOC — this rule covers
        raw Cypher generally.)

        AST-based, not a line scan: Cypher only matters when it is *used* (assigned,
        passed, returned, interpolated). String literals that are inert bare
        expression statements — docstrings AND mid-body ``USAGE EXAMPLES`` blocks —
        legitimately quote Cypher and are skipped by node identity. f-string literal
        parts are scanned (a marker interpolated into a query is still authored
        Cypher). This keeps the rule quiet on the docstring Cypher examples that live
        throughout ``core/utils`` while still catching real leaks anywhere in core/.

        Two anchors decide whether a literal is Cypher: a paren/sigil-anchored
        marker anywhere in the string (``CYPHER_MARKERS``, this class), OR a clause
        keyword at its head (``cypher_vocabulary.leading_cypher_clause``, shared
        with SKUEL030 and CYP011). See the ``CYPHER_MARKERS`` block for the full
        reasoning, including why only one of the two anchors masks comments. The
        head anchor is what covers the statement families a substring test cannot
        see — ``RETURN``-only queries, ``SHOW INDEXES``, ``PROFILE``/``EXPLAIN``,
        and ``DELETE`` / ``DETACH DELETE`` / ``SET`` / ``REMOVE`` / ``LOAD CSV``
        statements — without lighting up prose that merely names a clause.

        Relocate the query into an adapter backend behind a ``core/ports``
        protocol (see the connection-fetch / relationship / ingestion backends
        for the pattern).

        Suppress: # skuel-lint: disable=SKUEL021 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL021 -- <reason>
        """
        if self._is_file_suppressed(content, "SKUEL021"):
            return

        if tree is None:
            return

        reported_lines: set[int] = set()

        for node, marker in self.iter_authored_cypher(
            tree, self._inert_ids_for(tree), self._node_index_for(tree)
        ):
            line_num = node.lineno
            # One violation per source line (matches the old line-granularity and
            # collapses the several Constant parts an f-string splits into).
            if line_num in reported_lines:
                continue
            # Per-line suppression honours a comment on the literal's first line.
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL021"):
                continue

            reported_lines.add(line_num)
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL021",
                    message=f"Raw Cypher ('{marker.strip()}') authored above the boundary",
                    suggestion=(
                        "Relocate the query to an adapter backend "
                        "(adapters/persistence/neo4j/) behind a core/ports protocol (ADR-044)"
                    ),
                    line_content=line.strip(),
                )
            )

    # SKUEL033: the trees whose "Cypher in docstrings OK?" cell reads **No** in
    # SERVICE_DOCSTRING_STYLE.md § Where this applies. Transcribed from that
    # table rather than chosen here, so the rule cannot outgrow the document it
    # enforces — and `core/utils/`, whose cell reads **Yes**, is absent for the
    # same reason. That exclusion is not a concession: measured at introduction,
    # `core/utils/` had ZERO head-position hits (its docstring Cypher all sits in
    # `query='MATCH ...'` example lines), so excluding it cost no coverage while
    # keeping the rule from contradicting its own source of truth.
    DOCSTRING_INTENT_ONLY_TREES: ClassVar[tuple[str, ...]] = (
        "core/services/",
        "core/orchestrator/",
        "core/ports/",
        "core/models/",
    )

    # SKUEL033 shape 2: how many clause-leading lines make a docstring host a
    # QUERY rather than reference a clause. Two, measured — not chosen.
    #
    # Scored over the four in-scope trees at introduction (#875):
    #
    #   any clause word anywhere  54 docstrings — 20 of them "AI services are
    #                                OPTIONAL", 1 "Export as CSV". Unusable.
    #   >=1 clause-leading line    8 docstrings — 5 legitimate: the four
    #                                `query_types.py` row-shape refs whose
    #                                ``RETURN <alias>`` opens a line inside
    #                                backticks, plus one WRAPPED SENTENCE
    #                                ("the MEGA-QUERY's OPTIONAL\nMATCH
    #                                collects ..."). 62% precision.
    #   >=2 clause-leading lines   3 docstrings — all three real query blocks,
    #                                zero false positives.
    #
    # A wrapped sentence is why 1 cannot be the threshold: prose breaking across
    # a line boundary puts a clause word at a line head with an operand after it,
    # and no amount of tuning distinguishes that from a one-line query. Requiring
    # a SECOND such line asks for the thing a query has and a sentence does not —
    # more than one clause.
    #
    # The two must also be in the SAME contiguous run of non-blank lines, and
    # that is not a refinement — it is the difference between a sound predicate
    # and one that only happens to score well on today's corpus (Codex P2, #875).
    # A docstring documenting TWO non-adjacent aliases — entirely legitimate
    # under the style guide, and the shape `query_types.py` is one blank line away
    # from — would otherwise reach the threshold on two prose references and be
    # flagged. That matters more than a WARNING usually would, because SKUEL033
    # DOES fail `--strict`: a false positive here blocks CI and the only escapes
    # are deleting sanctioned documentation or suppressing the rule.
    #
    # A query survives this test because its own continuation lines (WHERE / AND /
    # ORDER BY / an indented field list) are non-blank, so the whole statement is
    # one run; prose separates its paragraphs with blank lines. Verified on all
    # three real sites: none has adjacent clause lines, and every one is a single
    # non-blank run.
    #
    # The threshold's failure direction is a MISS: a one-line query embedded
    # mid-docstring stays legal, as does a query split across a blank line. That
    # is deliberate and asserted by `test_single_clause_line_is_not_flagged` — for
    # a rule whose job is to name a documented gap, a quiet miss is recoverable
    # and a false failure trains authors to suppress. Raising coverage here means
    # finding a signal a wrapped sentence cannot have, NOT lowering the threshold.
    DOCSTRING_QUERY_BLOCK_MIN_CLAUSE_LINES: ClassVar[int] = 2

    # Delimiters and string prefixes to shave off a PHYSICAL source line before
    # matching. Only the outermost pair can appear on a docstring's own lines.
    _DOCSTRING_EDGE_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"""^(?:[rRbBuUfF]{0,2})(?:\"\"\"|''')|(?:\"\"\"|''')$"""
    )

    def _docstring_query_lines(self, lines: list[str], start: int, end: int) -> list[int]:
        """ABSOLUTE source line numbers, inside a docstring, that are Cypher.

        Reads PHYSICAL SOURCE LINES, never the AST string value, and that is the
        third and last subtraction this helper needed (Codex P2 ×3, #875). An AST
        string is a DECODED value: `clean=False` stops the dedenting, but `\\n`
        escapes have already become real newlines, so `splitlines()` invents
        physical lines that do not exist. A one-source-line docstring written with
        `\\n` escapes produced four "lines" and reported the violation PAST THE
        END OF THE FILE with empty diagnostic context. Its predecessor bug was the
        cleaned-vs-raw off-by-one. Both are the same mistake — treating a string
        value's offsets as source coordinates.

        Source lines ARE the coordinates, so there is no mapping left to get
        wrong. The alternative on offer was a decoded-to-source line map; that
        grows a classifier, which is the shape #868 watched generate a new finding
        every round. Three rounds on one helper is the documented stop signal, and
        what converged there was narrowing the claim and writing the limit down.

        The claim is now exactly: **two or more physical source lines, inside one
        docstring, each of which is itself a Cypher clause.** Consequences, all
        deliberate, all fail-safe, all asserted by tests:

        * a docstring squeezed onto ONE physical line is never a query block, no
          matter what its decoded value looks like;
        * a line opening with a BACKTICK is a reference, never query text — this
          killed rounds 1 and 2 (a sanctioned ``RETURN <alias>`` combining with a
          second one, separated then adjacent) and costs no coverage, since real
          embedded queries carry no per-line markers and a ```cypher fence keeps
          its markers on their own lines;
        * the first NON-BLANK line is the summary, which the head check owns.

        `leading_cypher_clause` stays the only matcher — the same anchor the head
        check, SKUEL021 and SKUEL030 read, so there is no further copy to drift.
        """
        found: list[int] = []
        seen_head = False
        for lineno in range(max(start, 1), min(end, len(lines)) + 1):
            text = self._DOCSTRING_EDGE_RE.sub("", lines[lineno - 1].strip()).strip()
            if not seen_head:
                # The first NON-BLANK line is the summary. Skipping by position
                # instead would skip nothing when the opening quotes sit alone on
                # their line, and would double-report that docstring's summary.
                if text:
                    seen_head = True
                continue
            if text.startswith("`"):
                continue  # a literal reference, or a fence marker — never query text
            if leading_cypher_clause(text) is not None:
                found.append(lineno)
        return found

    def _query_block_run(self, lines: list[str], candidates: list[int]) -> list[int]:
        """The first run of >=N ``candidates`` sharing one contiguous non-blank span.

        Returns the RUN, not a bool, so the violation anchors to the query's own
        first line even when a lone prose reference sits above it — reporting
        `candidates[0]` would point at the reference and send the reader to the one
        line that is allowed to stay.
        """
        if len(candidates) < self.DOCSTRING_QUERY_BLOCK_MIN_CLAUSE_LINES:
            return []
        run = [candidates[0]]
        for previous, current in itertools.pairwise(candidates):
            # Contiguous run = no BLANK line between them. Intervening non-blank
            # lines are the query's own continuations (WHERE / AND / field list).
            separated = any(
                not lines[gap - 1].strip()
                for gap in range(previous + 1, current)
                if 0 < gap <= len(lines)
            )
            run = [current] if separated else [*run, current]
            if len(run) >= self.DOCSTRING_QUERY_BLOCK_MIN_CLAUSE_LINES:
                return run
        return []

    def _check_docstring_cypher(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL033 [WARNING]: an above-boundary docstring states intent, not Cypher.

        The mechanised half of SERVICE_DOCSTRING_STYLE.md § Where this applies.
        That doc, and CLAUDE.md after it, both stated the rule and then recorded
        that nothing enforced it — the doc even specified the shape ("a
        *warning-level* lint ... that flags Cypher-shaped fragments in
        docstrings"). Left to convention it rotted: 14 docstrings across 6 files
        opened with `MERGE`/`DELETE`/`CREATE` naming the edge their backend
        writes, and one of them had quietly become a lint fixture.

        TWO SHAPES, one standard, both reading the shared
        `cypher_vocabulary.leading_cypher_clause` — the same anchor SKUEL021 and
        SKUEL030 read, so there is no fourth copy to drift:

        1. HEAD — the docstring OPENS with a clause. It is describing itself in
           mechanism terms, which is what the style guide forbids.
        2. QUERY BLOCK — `DOCSTRING_QUERY_BLOCK_MIN_CLAUSE_LINES` or more
           non-head lines are each themselves Cypher, i.e. the docstring HOSTS a
           query (classically indented under a `Pattern:` heading). The style
           guide named this shape in writing as "still a violation of this
           document that the rule does not catch"; #875 closed it after
           measuring, and all three sites it found had DRIFTED from the backend
           they claimed to document — one advertised a whole `entry` node where
           the backend returns 14 flat scalars.

        A docstring that merely NAMES a clause mid-sentence stays legal under
        both shapes: it is prose about a neighbour, not documentation of itself.
        That is the distinction `CYPHER_LEADING_CLAUSES` already draws, and it is
        what keeps this rule off `query_types.py`'s row-shape references — where
        the ``RETURN <alias>`` IS the contract, because nothing statically links
        a Cypher alias to a TypedDict key.

        Suppress: # skuel-lint: disable=SKUEL033 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL033 -- <reason>
        """
        if tree is None or self._is_file_suppressed(content, "SKUEL033"):
            return

        docstring_owners = (ast.AsyncFunctionDef, ast.ClassDef, ast.FunctionDef, ast.Module)

        for node in self._nodes(tree, *docstring_owners):
            if not isinstance(node, docstring_owners):
                continue  # already true — narrows the join type for get_docstring
            doc = (ast.get_docstring(node) or "").strip()
            if not doc:
                continue

            clause = leading_cypher_clause(doc)

            # Report on the docstring's own first line, not the def's — that is
            # where a reader looks. But HONOUR a suppression anywhere in the
            # docstring's line span: for a multi-line docstring the only place a
            # real comment can go is after the closing quotes, since an interior
            # `#` is just more string content. Checking the opening line alone
            # made the documented escape unusable on exactly the docstrings most
            # likely to need it, and left SKUEL026 reporting the closing-line
            # comment as suppressing nothing (Codex P2, #868).
            body = getattr(node, "body", None)
            expr = body[0] if body else node
            start = getattr(expr, "lineno", 1)
            end = getattr(expr, "end_lineno", None) or start

            # The block half reads PHYSICAL SOURCE LINES over the docstring's own
            # span, so its results are already source line numbers — an AST string
            # value's offsets are not source coordinates (see
            # `_docstring_query_lines`).
            block = self._query_block_run(lines, self._docstring_query_lines(lines, start, end))
            if clause is None and not block:
                continue
            # Only a REAL comment token suppresses. Every line in the span except
            # the closing one is string content, so scanning raw lines would let a
            # docstring suppress itself by quoting the escape.
            comments = self._comment_lines(content)
            if any(
                self._is_line_suppressed(comments[lineno], "SKUEL033")
                for lineno in range(start, end + 1)
                if lineno in comments
            ):
                continue

            # HEAD outranks QUERY BLOCK: a docstring that both opens with a clause
            # and hosts a block is one violation with one fix, and the head is the
            # line a reader lands on. One report per docstring either way.
            if clause is not None:
                report_line = start
                message = (
                    f"Docstring opens with the Cypher clause '{clause.strip()}' — "
                    "above the boundary a docstring states intent, not mechanism"
                )
            else:
                # Point at the query's FIRST line, not the docstring's — the block
                # is what has to go, and it can sit far below the summary. Already
                # a source line number; no offset arithmetic left to get wrong.
                report_line = block[0]
                message = (
                    f"Docstring hosts a Cypher query ({len(block)} clause lines) — "
                    "above the boundary a docstring states intent, not mechanism"
                )

            line = lines[report_line - 1] if 0 < report_line <= len(lines) else ""

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=report_line,
                    column=getattr(expr, "col_offset", 0),
                    severity=Severity.WARNING,
                    rule_id="SKUEL033",
                    message=message,
                    suggestion=(
                        "Say what the operation means and guarantees; leave the query to "
                        "the backend docstring (docs/patterns/SERVICE_DOCSTRING_STYLE.md). "
                        "MERGE is an upsert — state the idempotency, don't flatten to 'Create'"
                    ),
                    line_content=line.strip(),
                    # So SKUEL026's audit knows a closing-line comment is USED.
                    suppression_span=(start, end),
                )
            )

    # =========================================================================
    # ERROR RULES
    # =========================================================================

    # SKUEL002: the SemanticRelationshipType member names. A string literal whose
    # value IS one of these (exact match) is a magic string standing in for the enum.
    SEMANTIC_TYPE_NAMES: ClassVar[frozenset[str]] = frozenset(
        {
            "REQUIRES_THEORETICAL_UNDERSTANDING",
            "REQUIRES_PRACTICAL_APPLICATION",
            "REQUIRES_CONCEPTUAL_FOUNDATION",
            "BUILDS_ON_FOUNDATION",
            "HAS_BROADER_CONCEPT",
            "HAS_NARROWER_CONCEPT",
            "SHARES_PRINCIPLE_WITH",
            "ANALOGOUS_TO",
        }
    )

    def _check_semantic_type_strings(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL002 [ERROR]: Use SemanticRelationshipType enum, not magic strings.

        AST-based, docstring-aware (same model as SKUEL021): flags a *used* string
        Constant whose value is exactly a SemanticRelationshipType member name.
        Inert bare-string statements (docstrings, USAGE EXAMPLES blocks) and
        comments are never string nodes in play, so prose mentioning a semantic
        type name cannot trip the rule. Exact-value matching means a name embedded
        in a longer string (e.g. quoted inside documentation text) is not flagged —
        only a literal standing in for the enum member is.
        """
        if tree is None:
            return

        inert_ids = self._inert_ids_for(tree)
        reported_lines: set[int] = set()

        for node in self._nodes(tree, ast.Constant):
            if not isinstance(node.value, str):
                continue
            if id(node) in inert_ids:
                continue
            if node.value not in self.SEMANTIC_TYPE_NAMES:
                continue

            line_num = node.lineno
            if line_num in reported_lines:
                continue
            reported_lines.add(line_num)
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL002",
                    message=f"Magic string '{node.value}' - use enum instead",
                    suggestion=f"Use SemanticRelationshipType.{node.value}",
                    line_content=line.strip(),
                )
            )

    def _check_is_err_usage(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL003 [ERROR]: Use .is_error instead of deprecated .is_err.
        """
        if "lint_skuel" in str(file_path):
            return

        pattern = r"\.is_err\b"

        for match in re.finditer(pattern, content):
            line_num = content[: match.start()].count("\n") + 1
            line = lines[line_num - 1]
            col = match.start() - content[: match.start()].rfind("\n") - 1

            if ".is_error" in line:
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=col,
                    severity=Severity.ERROR,
                    rule_id="SKUEL003",
                    message="Deprecated .is_err - use .is_error instead",
                    suggestion="Replace .is_err with .is_error",
                    fix_available=True,
                    original_text=".is_err",
                    fixed_text=".is_error",
                    line_content=line.strip(),
                )
            )

    # =========================================================================
    # WARNING RULES
    # =========================================================================

    # SKUEL005: method names exempt from the Result[T] contract — cache-style
    # utilities and event-style fire-and-forget handlers (mirrors the old
    # line-substring patterns, translated onto the method NAME).
    RESULT_EXEMPT_NAMES: ClassVar[frozenset[str]] = frozenset(
        {"get", "set", "delete", "clear", "get_hit_rate", "is_expired"}
    )
    RESULT_EXEMPT_PREFIXES: ClassVar[tuple[str, ...]] = (
        "handle_",
        "learn_from_",
        "increment_",
        "ensure_",
    )

    # Annotation text that satisfies SKUEL005: `Result`, `Result[T]`,
    # `Result[T] | None`, and string forward-refs thereof. Word-bounded so
    # `LintResult` / `Results` don't pass.
    _RESULT_ANNOTATION_RE: ClassVar[re.Pattern[str]] = re.compile(r"\bResult\b")

    def _check_result_return_types(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL005 [WARNING]: Service methods should return Result[T].

        AST-based: flags every top-level-or-method ``async def`` (not nested
        inside another function) whose return annotation does not reference
        ``Result`` — including multi-line signatures, which the old
        single-physical-line check was completely blind to. Functions without a
        return annotation are not flagged (mypy's disallow_untyped_defs owns
        missing annotations in core.services).

        Skips: private methods (``_``-prefixed), ``@classmethod`` factories, and
        the utility-name exemptions in RESULT_EXEMPT_NAMES / _PREFIXES.

        The ``# skuel-lint: disable=SKUEL005`` comment is honored on any line of
        the def header (the ``async def`` line through the line before the body),
        so a suppression survives ruff-format wrapping a long signature; the
        violation carries that span for the SKUEL026 audit.
        """
        if "protocol" in str(file_path).lower():
            return

        if self._is_file_suppressed(content, "SKUEL005"):
            return
        if tree is None:
            return

        # Functions nested inside another function/lambda are helpers, not the
        # service surface — collect them so the main walk can skip them. Methods
        # of Protocol classes are contract stubs, not implementations — the
        # implementing service is where the Result[T] contract is enforced
        # (protocols declared in *protocol*-named files are already exempt via
        # the file-name check; this catches Protocol classes declared inline).
        nested_ids: set[int] = set()
        for scope in self._nodes(
            tree, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef
        ):
            if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                for child in ast.walk(scope):
                    if child is not scope and isinstance(child, ast.AsyncFunctionDef):
                        nested_ids.add(id(child))
            elif isinstance(scope, ast.ClassDef) and any(
                (isinstance(base, ast.Name) and base.id == "Protocol")
                or (isinstance(base, ast.Attribute) and base.attr == "Protocol")
                for base in scope.bases
            ):
                for child in ast.walk(scope):
                    if isinstance(child, ast.AsyncFunctionDef):
                        nested_ids.add(id(child))

        for node in self._nodes(tree, ast.AsyncFunctionDef):
            if id(node) in nested_ids:
                continue
            if node.returns is None:
                continue
            name = node.name
            if name.startswith("_"):
                continue
            if name in self.RESULT_EXEMPT_NAMES or name.startswith(self.RESULT_EXEMPT_PREFIXES):
                continue
            # @classmethod factories (dataclass builders, not service methods)
            if any(
                (isinstance(d, ast.Name) and d.id == "classmethod")
                or (isinstance(d, ast.Attribute) and d.attr == "classmethod")
                for d in node.decorator_list
            ):
                continue
            if self._RESULT_ANNOTATION_RE.search(ast.unparse(node.returns)):
                continue

            start = node.lineno
            end = max(start, node.body[0].lineno - 1) if node.body else start
            # Suppression: any def-header line (span recorded on the violation).
            if any(
                self._is_line_suppressed(lines[i], "SKUEL005")
                for i in range(start - 1, min(end, len(lines)))
            ):
                continue

            line = lines[start - 1] if 0 < start <= len(lines) else ""
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=start,
                    column=node.col_offset,
                    severity=Severity.WARNING,
                    rule_id="SKUEL005",
                    message="Service method should return Result[T]",
                    suggestion="Change return type to Result[T]",
                    line_content=line.strip(),
                    suppression_span=(start, end),
                )
            )

    def _check_string_result_fail(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL007 [WARNING]: Use Errors factory instead of string Result.fail().

        Scope: services + inbound/presentation layers (adapters/inbound/, ui/,
        api/) — see the shared widened gate in _lint_file.

        Two string shapes: a literal first argument (``Result.fail("...")`` /
        f-string) and a ``str(...)`` wrap (``Result.fail(str(e))`` /
        ``Result.fail(str(result.error))``). The latter is how real violations
        dodged the literal-only pattern — error propagation should be
        ``Result.fail(result)``, exception paths an Errors factory call.
        """
        pattern = r'Result\.fail\s*\(\s*(?:f?["\']|str\s*\()'

        for match in re.finditer(pattern, content):
            line_num = content[: match.start()].count("\n") + 1
            line = lines[line_num - 1]

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=0,
                    severity=Severity.WARNING,
                    rule_id="SKUEL007",
                    message="String-based Result.fail() - use Errors factory",
                    suggestion=(
                        "Use Errors.validation(), Errors.not_found(), etc.; "
                        "propagate failures with Result.fail(result)"
                    ),
                    line_content=line.strip(),
                )
            )

    def _check_backend_wrappers(self, file_path: Path, rel_path: Path, content: str) -> None:
        """
        SKUEL008 [WARNING]: No wrapper classes around UniversalNeo4jBackend.

        Exception: Curriculum backends (ls, lp, moc, ku) legitimately extend
        UniversalNeo4jBackend to add domain-specific methods.
        """
        if "universal_backend" in str(file_path):
            return

        # Skip curriculum backends - these legitimately extend for domain methods
        if any(backend in str(file_path) for backend in self.CURRICULUM_BACKENDS):
            return

        if "UniversalNeo4jBackend" not in content:
            return

        pattern = r"class\s+(\w+Backend)\([^)]*UniversalNeo4jBackend"
        lines = content.split("\n")
        for match in re.finditer(pattern, content):
            class_name = match.group(1)
            line_num = content[: match.start()].count("\n") + 1

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=0,
                    severity=Severity.WARNING,
                    rule_id="SKUEL008",
                    message=f"Wrapper class '{class_name}' around UniversalNeo4jBackend",
                    suggestion="Use UniversalNeo4jBackend directly (100% dynamic pattern)",
                    line_content=lines[line_num - 1].strip() if line_num <= len(lines) else "",
                )
            )

    def _check_hasattr_usage(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL011 [WARNING]: No hasattr() in production code.
        """
        if self._is_file_suppressed(content, "SKUEL011"):
            return

        file_str = str(file_path)
        # Sort functions use hasattr for generic attribute access
        if "sort_functions.py" in file_str:
            return

        pattern = r"\bhasattr\s*\("

        # Track docstring state to skip mentions in docstrings
        in_docstring = False
        docstring_delim = None
        docstring_lines: set[int] = set()
        for i, line in enumerate(lines, start=1):
            stripped = line.strip()
            for delim in ('"""', "'''"):
                count = stripped.count(delim)
                if count >= 2 and stripped.startswith(delim):
                    docstring_lines.add(i)
                elif count == 1:
                    if not in_docstring:
                        in_docstring = True
                        docstring_delim = delim
                    elif docstring_delim == delim:
                        in_docstring = False
                        docstring_delim = None
            if in_docstring:
                docstring_lines.add(i)

        for match in re.finditer(pattern, content):
            line_num = content[: match.start()].count("\n") + 1
            line = lines[line_num - 1]

            # Skip comments and docstrings
            if line.strip().startswith("#") or line_num in docstring_lines:
                continue

            # Skip if hasattr appears after a # comment on the same line
            col = match.start() - content[: match.start()].rfind("\n") - 1
            before_match = line[:col]
            if "#" in before_match:
                continue

            if self._is_line_suppressed(line, "SKUEL011"):
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=col,
                    severity=Severity.WARNING,
                    rule_id="SKUEL011",
                    message="hasattr() usage - use Protocol/isinstance instead",
                    suggestion="Use isinstance(obj, Protocol) or explicit attribute checks",
                    line_content=line.strip(),
                )
            )

    def _check_lambda_usage(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL012 [WARNING]: No lambda expressions - use named functions.
        """
        if self._is_file_suppressed(content, "SKUEL012"):
            return

        file_str = str(file_path)
        if "/examples/" in file_str or "/scripts/" in file_str:
            return

        pattern = r"\blambda\s+\w*\s*:"

        for match in re.finditer(pattern, content):
            line_num = content[: match.start()].count("\n") + 1
            line = lines[line_num - 1]

            # Skip comments and docstrings
            stripped = line.strip()
            if stripped.startswith("#") or '"""' in line or "'''" in line:
                continue

            if self._is_line_suppressed(line, "SKUEL012"):
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=match.start() - content[: match.start()].rfind("\n") - 1,
                    severity=Severity.WARNING,
                    rule_id="SKUEL012",
                    message="Lambda expression - use named function instead",
                    suggestion="Use operator.attrgetter/itemgetter for simple extraction; define a named helper only for domain logic or None-fallback",
                    line_content=line.strip(),
                )
            )

    # SKUEL013: relationship type names that must go through the RelationshipName
    # enum. A string literal whose value IS one of these (exact match) is a magic
    # string standing in for the enum member.
    #
    # Read straight from `RelationshipName` in `core/models/relationship_names.py`
    # by AST-parsing the declaration site — no import, so the linter still carries
    # no runtime dependency on `core/`. This replaced a 170-entry hand-mirror that
    # had already drifted once to a ~30-value subset with four stale names,
    # silently under-enforcing the rule for months. A parser cannot drift.
    @property
    def RELATIONSHIP_NAMES(self) -> frozenset[str]:  # noqa: N802  (was a ClassVar constant)
        """Every registered RelationshipName value."""
        return load_vocabulary().relationships

    def _check_relationship_name_strings(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL013 [WARNING]: Use RelationshipName enum instead of magic strings.

        AST-based, docstring-aware (same model as SKUEL021): flags a *used* string
        Constant whose value is exactly a relationship type name. Comments and
        inert bare-string statements (docstrings, USAGE EXAMPLES blocks) never
        reach the check, and exact-value matching means a relationship name inside
        a longer string (Cypher text, prose) is not flagged — which structurally
        replaces the old 10-line "am I inside a Cypher query" lookback heuristic.
        Cypher itself cannot legitimately exist in this rule's scope anyway:
        SKUEL021 bans it across core/.

        Suppressible: boundary-shaped literals (e.g. mapping an EXTERNAL system's
        status/type string that merely collides with a relationship name) are
        legitimate — annotate with `# skuel-lint: disable=SKUEL013 -- <reason>`.
        """
        if tree is None:
            return
        if self._is_file_suppressed(content, "SKUEL013"):
            return

        inert_ids = self._inert_ids_for(tree)
        reported: set[tuple[int, str]] = set()

        for node in self._nodes(tree, ast.Constant):
            if not isinstance(node.value, str):
                continue
            if id(node) in inert_ids:
                continue
            if node.value not in self.RELATIONSHIP_NAMES:
                continue

            line_num = node.lineno
            if (line_num, node.value) in reported:
                continue
            reported.add((line_num, node.value))
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL013"):
                continue
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=node.col_offset,
                    severity=Severity.WARNING,
                    rule_id="SKUEL013",
                    message=f"Magic string '{node.value}' - use RelationshipName enum",
                    suggestion=f"Use RelationshipName.{node.value}",
                    line_content=line.strip(),
                )
            )

    # SKUEL014: entity-type identifiers that must be compared via the
    # EntityType / NonEntityDomain enums, never as raw strings.
    #
    # Canonical source of truth: `EntityType` + `NonEntityDomain` in
    # `core/models/enums/` — ENTITY_TYPE_ENUM_VALUES is the FULL set of both
    # enums' values. Mirrored here because the linter deliberately has no
    # runtime dependency on `core/`. Keep in sync — `TestEntityTypeCatalogDrift`
    # in `test_lint_skuel.py` pins the contract (the catalog previously drifted
    # to 22 of 29 values: all six *_template types, user_entry, and the
    # group/calendar/learning NonEntityDomain values were missing).
    ENTITY_TYPE_ENUM_VALUES: ClassVar[frozenset[str]] = frozenset(
        {
            # EntityType — Activity domains
            "task",
            "habit",
            "goal",
            "event",
            "choice",
            "principle",
            # EntityType — Activity templates
            "task_template",
            "habit_template",
            "goal_template",
            "event_template",
            "choice_template",
            "principle_template",
            # EntityType — Curriculum
            "ku",
            "path_step",
            "learning_path",
            "exercise",
            # EntityType — Forms
            "form_template",
            "form_submission",
            # EntityType — Learning loop
            "user_entry",
            "entry_report",
            "activity_report",
            "interaction",
            # EntityType — Other
            "revised_exercise",
            "life_path",
            "resource",
            # NonEntityDomain
            "finance",
            "group",
            "calendar",
            "learning",
        }
    )

    # Stale identifiers from removed/renamed entity types. Comparing against one
    # of these is doubly wrong (magic string AND a type that no longer exists) —
    # kept in the catalog so the stale comparison is surfaced, not silently dead.
    # Hand-curated: not pinned to any enum, prune when a name stops appearing.
    LEGACY_ENTITY_TYPE_ALIASES: ClassVar[frozenset[str]] = frozenset(
        {
            "article",
            "lesson",
            "submission",
            "exercise_submission",
            "submission_report",
            "journal",
            "je_input",
            "je_output",
        }
    )

    ENTITY_TYPE_STRINGS: ClassVar[frozenset[str]] = (
        ENTITY_TYPE_ENUM_VALUES | LEGACY_ENTITY_TYPE_ALIASES
    )

    @staticmethod
    def _mentions_enum_name(node: ast.AST) -> bool:
        """True if any Name inside ``node`` is EntityType / NonEntityDomain / Domain —
        the comparison already routes through an enum (e.g. ``EntityType.TASK.value
        == raw``), so a string operand is not a magic-string violation. Domain is
        included because its values overlap the catalog ("learning", "finance",
        ...) — a comparison routed through Domain is enum-safe, just a different
        taxonomy than this rule's suggestion."""
        return any(
            isinstance(n, ast.Name) and n.id in ("EntityType", "NonEntityDomain", "Domain")
            for n in ast.walk(node)
        )

    def _check_entity_type_strings(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL014 [WARNING]: Use EntityType/NonEntityDomain enum instead of magic strings.

        AST-based: flags COMPARISONS against raw entity-type strings — the shapes
        that should route through the enum:

        - equality:    ``entity_type == "task"``   (either side, case-insensitive)
        - membership:  ``"task" in contexts``      (string on the left)
        - membership:  ``entity_type in ("task", "goal")`` (literal container)

        A Compare that already references EntityType / NonEntityDomain anywhere in it
        (e.g. ``EntityType.TASK.value == raw``) is exempt — the enum is in play.
        Plain string literals outside comparisons (dict keys, log messages,
        docstrings) are deliberately NOT flagged: "task" the word is ubiquitous;
        only comparison context makes it an entity-type discriminator.

        Suppressible: boundary-shaped comparisons against a LOCAL taxonomy whose
        values merely collide with entity-type names (form-state protocols, tab
        ids, source-kind unions, display labels) are legitimate — annotate with
        `# skuel-lint: disable=SKUEL014 -- <reason>`.
        """
        if tree is None:
            return
        if self._is_file_suppressed(content, "SKUEL014"):
            return

        reported_lines: set[int] = set()

        def flag(line_num: int, col: int, value: str) -> None:
            if line_num in reported_lines:
                return
            reported_lines.add(line_num)
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL014"):
                return
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=col,
                    severity=Severity.WARNING,
                    rule_id="SKUEL014",
                    message=f"Magic string '{value}' - use EntityType/NonEntityDomain enum",
                    suggestion=f"Use EntityType.{value.upper()} or NonEntityDomain.{value.upper()}",
                    line_content=line.strip(),
                )
            )

        def entity_string(node: ast.expr) -> ast.Constant | None:
            """The node as an entity-type string Constant, else None."""
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value.lower() in self.ENTITY_TYPE_STRINGS
            ):
                return node
            return None

        for node in self._nodes(tree, ast.Compare):
            if self._mentions_enum_name(node):
                continue

            left = node.left
            for op, right in zip(node.ops, node.comparators, strict=True):
                if isinstance(op, ast.Eq | ast.NotEq):
                    for side in (left, right):
                        hit = entity_string(side)
                        if hit is not None:
                            flag(hit.lineno, hit.col_offset, str(hit.value))
                elif isinstance(op, ast.In | ast.NotIn):
                    # "task" in contexts — string on the left of `in`
                    hit = entity_string(left)
                    if hit is not None:
                        flag(hit.lineno, hit.col_offset, str(hit.value))
                    # entity_type in ("task", "goal") — literal container of strings
                    elif isinstance(right, ast.Tuple | ast.List | ast.Set):
                        for elt in right.elts:
                            hit = entity_string(elt)
                            if hit is not None:
                                flag(hit.lineno, hit.col_offset, str(hit.value))
                                break
                left = right

    def _check_print_statements(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL015 [WARNING]: No print() in production code - use logger.

        Exception: CLI utilities, scripts, tests, docstrings, __main__ blocks.
        """
        if self._is_file_suppressed(content, "SKUEL015"):
            return

        file_str = str(file_path)
        # Directory-scoped exemptions: scripts, examples, debug utilities
        if any(
            pattern in file_str
            for pattern in ["/scripts/", "/examples/", "debug_", "lint_skuel.py", "dev"]
        ):
            return

        # Track context state
        in_docstring = False
        in_main_block = False
        docstring_delimiter = None

        for line_num, line in enumerate(lines, start=1):
            stripped = line.strip()

            # Track docstring state (handles multi-line docstrings)
            if not in_docstring:
                # Check for docstring start
                for delim in ['"""', "'''"]:
                    if delim in stripped:
                        # Count occurrences to detect single-line vs multi-line
                        count = stripped.count(delim)
                        if count == 1:
                            # Multi-line docstring starts
                            in_docstring = True
                            docstring_delimiter = delim
                            break
                        # Single-line docstring or line with string literal —
                        # skip this line entirely if it looks like a docstring
                        if count >= 2 and stripped.startswith(delim):
                            break
            else:
                # Check for docstring end
                if docstring_delimiter and docstring_delimiter in stripped:
                    in_docstring = False
                    docstring_delimiter = None
                continue  # Skip all lines inside docstrings

            # Track __main__ block
            if 'if __name__ == "__main__"' in line or "if __name__ == '__main__'" in line:
                in_main_block = True
                continue

            # Skip if in __main__ block (rest of file after that)
            if in_main_block:
                continue

            # Skip comments
            if stripped.startswith("#"):
                continue

            # Skip doctest examples (>>> prefix)
            if stripped.startswith(">>>"):
                continue

            # Check for print() calls
            pattern = r"\bprint\s*\("
            for match in re.finditer(pattern, line):
                # Skip if it's a comment on the same line before print
                before_print = line[: match.start()]
                if "#" in before_print:
                    continue

                # Skip if print is inside a string (rough heuristic)
                # Count quotes before the print to detect if we're in a string
                quote_count = before_print.count('"') + before_print.count("'")
                if quote_count % 2 == 1:
                    continue  # Odd number of quotes = likely inside a string

                if self._is_line_suppressed(line, "SKUEL015"):
                    continue

                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=match.start(),
                        severity=Severity.WARNING,
                        rule_id="SKUEL015",
                        message="print() in production code - use logger instead",
                        suggestion="Use logger.info(), logger.debug(), or logger.error()",
                        line_content=line.strip(),
                    )
                )

    # SKUEL016: precompiled once — this rule runs on every non-test file, and
    # per-call re.search with an inline pattern made it the single hottest
    # checker in a full scan before the `poetry` content pre-filter below.
    POETRY_PATTERNS: ClassVar[tuple[tuple[re.Pattern[str], str, str], ...]] = (
        (re.compile(r"\bpoetry\s+install\b", re.IGNORECASE), "poetry install", "uv sync"),
        (re.compile(r"\bpoetry\s+add\b", re.IGNORECASE), "poetry add", "uv add"),
        (re.compile(r"\bpoetry\s+remove\b", re.IGNORECASE), "poetry remove", "uv remove"),
        (re.compile(r"\bpoetry\s+run\b", re.IGNORECASE), "poetry run", "uv run"),
        (re.compile(r"\bpoetry\s+lock\b", re.IGNORECASE), "poetry lock", "uv lock"),
        (re.compile(r"\bpoetry\s+update\b", re.IGNORECASE), "poetry update", "uv lock --upgrade"),
        (re.compile(r"\bpoetry\.lock\b", re.IGNORECASE), "poetry.lock", "uv.lock"),
        (re.compile(r"\[tool\.poetry\b", re.IGNORECASE), "[tool.poetry]", "[project]"),
    )

    def _check_poetry_references(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL016 [WARNING]: No stale Poetry references — SKUEL uses uv.

        Catches: poetry install, poetry add, poetry run, poetry.lock,
        [tool.poetry], pyproject.toml poetry sections.

        Line-based, so comments and docstrings are in scope on purpose: a
        docstring that still says `poetry install` is a stale instruction. Tests
        are gated out at dispatch; the only other exemption is the explicit,
        SKUEL026-audited comment.

        Suppress: # skuel-lint: disable=SKUEL016 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL016 -- <reason>
        """
        # Cheap pre-filter: every pattern contains the literal "poetry".
        if "poetry" not in content.lower():
            return
        if self._is_file_suppressed(content, "SKUEL016"):
            return

        for line_num, line in enumerate(lines, start=1):
            if self._is_line_suppressed(line, "SKUEL016"):
                continue
            for pattern, match_text, replacement in self.POETRY_PATTERNS:
                match = pattern.search(line)
                if match:
                    self.result.violations.append(
                        Violation(
                            file_path=rel_path,
                            line_number=line_num,
                            column=match.start(),
                            severity=Severity.WARNING,
                            rule_id="SKUEL016",
                            message=f"Stale Poetry reference '{match_text}' — SKUEL uses uv",
                            suggestion=f"Replace with: {replacement}",
                            line_content=line.strip(),
                        )
                    )
                    break  # Only report once per line

    # SKUEL031: precompiled like SKUEL016 — same scan breadth, same reason.
    # `pip\s+` (whitespace required) keeps the pip-audit tool name (`pip-audit`,
    # `pip_audit`) out of scope; `uv pip install` is caught on purpose (it
    # bypasses uv.lock just like bare pip).
    PIP_PATTERNS: ClassVar[tuple[tuple[re.Pattern[str], str, str], ...]] = (
        (
            re.compile(r"\bpip3?\s+install\b", re.IGNORECASE),
            "pip install",
            "uv add <pkg> (new dep) / uv sync (restore env)",
        ),
        (re.compile(r"\bpip3?\s+uninstall\b", re.IGNORECASE), "pip uninstall", "uv remove"),
        (
            re.compile(r"\bpip3?\s+freeze\b", re.IGNORECASE),
            "pip freeze",
            "uv export --format requirements.txt",
        ),
        (
            re.compile(r"\bpython3?\s+-m\s+pip\b", re.IGNORECASE),
            "python -m pip",
            "the uv equivalent (uv add / uv sync / uv remove)",
        ),
    )

    def _check_pip_references(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL031 [WARNING]: No stale pip references — SKUEL uses uv.

        Catches: pip/pip3 install|uninstall|freeze, python -m pip — including
        through uv's pip interface (`uv pip install`), which bypasses uv.lock.

        Line-based, so comments and docstrings are in scope on purpose: a
        docstring that still says `pip install X` is a stale instruction. Tests
        are gated out at dispatch; the only other exemption is the explicit,
        SKUEL026-audited comment.

        Suppress: # skuel-lint: disable=SKUEL031 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL031 -- <reason>
        """
        # Cheap pre-filter: every pattern contains the literal "pip".
        if "pip" not in content.lower():
            return
        if self._is_file_suppressed(content, "SKUEL031"):
            return

        for line_num, line in enumerate(lines, start=1):
            if self._is_line_suppressed(line, "SKUEL031"):
                continue
            for pattern, match_text, replacement in self.PIP_PATTERNS:
                match = pattern.search(line)
                if match:
                    self.result.violations.append(
                        Violation(
                            file_path=rel_path,
                            line_number=line_num,
                            column=match.start(),
                            severity=Severity.WARNING,
                            rule_id="SKUEL031",
                            message=f"Stale pip reference '{match_text}' — SKUEL uses uv",
                            suggestion=f"Replace with: {replacement}",
                            line_content=line.strip(),
                        )
                    )
                    break  # Only report once per line

    @staticmethod
    def _catches_bare_exception(handler_type: ast.expr | None) -> bool:
        """True if an except clause catches the bare ``Exception`` class —
        directly (``except Exception``) or inside a tuple, parenthesized or not
        (``except ValueError, Exception:``, ``except (ValueError, Exception) as e:``).
        ``except:`` (type None) is ruff E722's territory, not this rule's."""
        if isinstance(handler_type, ast.Name):
            return handler_type.id == "Exception"
        if isinstance(handler_type, ast.Tuple):
            return any(
                isinstance(elt, ast.Name) and elt.id == "Exception" for elt in handler_type.elts
            )
        return False

    def _check_broad_exception_catches(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL017 [WARNING]: Bare `except Exception` without justification.

        AST-based: flags every ``ast.ExceptHandler`` whose type resolves to
        ``Exception`` (bare Name or inside a tuple) — including formatter-wrapped
        clauses like ``except (\\n    Exception\\n) as e:`` that the old
        single-line regex was blind to. Docstring mentions are structurally
        immune (a string is not an ExceptHandler).

        Justification markers ``# intentional-broad:`` / ``# safety-net:`` are
        honored on the line above the ``except`` and on any line of the clause
        header (the ``except`` line through the line before the body). The
        ``# skuel-lint: disable=SKUEL017`` comment is honored on any header line
        (the violation carries that span for the SKUEL026 audit).

        Exceptions: test files, scripts/, CLI entrypoints, this linter.
        """
        file_str = str(file_path)

        # Skip files where broad catches are expected
        if any(
            skip in file_str
            for skip in [
                "lint_skuel.py",
                "/scripts/",
                "result_simplified.py",  # Monadic boundaries are annotated separately
            ]
        ):
            return

        if self._is_file_suppressed(content, "SKUEL017"):
            return
        if tree is None:
            return

        for node in self._nodes(tree, ast.ExceptHandler):
            if not self._catches_bare_exception(node.type):
                continue

            start = node.lineno
            end = max(start, node.body[0].lineno - 1) if node.body else start

            # Markers: line above the except + any clause-header line.
            marker_zone = lines[max(0, start - 2) : end]
            if any(
                "# intentional-broad:" in marker_line or "# safety-net:" in marker_line
                for marker_line in marker_zone
            ):
                continue

            # Suppression: any clause-header line (span recorded on the violation).
            if any(
                self._is_line_suppressed(lines[i], "SKUEL017")
                for i in range(start - 1, min(end, len(lines)))
            ):
                continue

            line = lines[start - 1] if 0 < start <= len(lines) else ""
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=start,
                    column=node.col_offset,
                    severity=Severity.WARNING,
                    rule_id="SKUEL017",
                    message="Bare `except Exception` — use specific exception types",
                    suggestion=(
                        "Import from core.utils.exception_types "
                        "(NEO4J_EXCEPTIONS, LLM_EXCEPTIONS, etc.) "
                        "or add `# intentional-broad: <reason>` comment"
                    ),
                    line_content=line.strip(),
                    suppression_span=(start, end),
                )
            )

    def _check_rich_only_field_access(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL018 [WARNING]: Direct access to RichUserContext RICH_ONLY_FIELDS.

        Flags `.<rich_field>` attribute reads outside whitelisted files. Writes
        (assignment targets) and the accessor methods (`.get_X()`, `.X_or_empty()`)
        are not flagged. The word boundary `\\b` anchors rejection of
        `.at_risk_habits_or_empty` (underscore is a word character).

        Whitelist: unified_user_context.py (accessor bodies),
        user_context_populator.py (rich-build writes), and all test files.
        """
        if self._is_file_suppressed(content, "SKUEL018"):
            return

        rel_str = str(rel_path).replace("\\", "/")
        if any(rel_str.endswith(w) for w in self.RICH_ONLY_WHITELIST):
            return

        field_alternatives = "|".join(sorted(self.RICH_ONLY_FIELDS))
        pattern = re.compile(rf"\.({field_alternatives})\b")

        in_docstring = False
        docstring_delim: str | None = None

        for line_num, line in enumerate(lines, start=1):
            stripped = line.strip()

            # Track docstring boundaries (skip doc examples)
            for delim in ('"""', "'''"):
                count = stripped.count(delim)
                if count >= 2:
                    pass
                elif count == 1:
                    if not in_docstring:
                        in_docstring = True
                        docstring_delim = delim
                    elif docstring_delim == delim:
                        in_docstring = False
                        docstring_delim = None

            if in_docstring:
                continue
            if stripped.startswith("#"):
                continue

            for match in pattern.finditer(line):
                field_name = match.group(1)
                col = match.start()

                # Skip writes: `.field =` (but not `==`). Look forward past whitespace.
                rest = line[match.end() :]
                rest_stripped = rest.lstrip()
                if rest_stripped.startswith("=") and not rest_stripped.startswith("=="):
                    continue

                if self._is_line_suppressed(line, "SKUEL018"):
                    continue

                strict, graceful = self.RICH_ONLY_ACCESSORS[field_name]
                if graceful is None:
                    suggestion = (
                        f"Use `{strict}` (strict, raises at standard depth). "
                        f"No graceful accessor — standard-depth read is a bug. "
                        f"See RichUserContext.RICH_ONLY_FIELDS."
                    )
                else:
                    suggestion = (
                        f"Use `{strict}` (strict, raises at standard depth) "
                        f"or `{graceful}` (graceful fallback). "
                        f"See RichUserContext.RICH_ONLY_FIELDS."
                    )
                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=col,
                        severity=Severity.WARNING,
                        rule_id="SKUEL018",
                        message=(
                            f"Direct read of UserContext rich-only field "
                            f"`.{field_name}` — use accessor"
                        ),
                        suggestion=suggestion,
                        line_content=line.strip(),
                    )
                )

    def _check_credential_env_reads(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL019 [ERROR / WARNING]: Credential-shaped env reads must route
        through ``get_credential()``.

        Detects three call shapes:
          os.getenv("KEY")              and  os.getenv("KEY", default)
          os.environ.get("KEY")         and  os.environ.get("KEY", default)
          os.environ["KEY"]             (subscript form)

        Severity is decided by name:
          ERROR    — key is in ``CREDENTIAL_CATALOG`` (mirrored from
                     credential_store.py).
          WARNING  — key matches ``CREDENTIAL_SHAPE_RE`` but isn't catalogued
                     yet (probably belongs in the catalog).

        Exempt files: the credential plumbing in ``CREDENTIAL_PLUMBING_FILES``
        (env reads ARE the implementation) and the linter itself. Tests are
        already filtered out by the caller in ``_lint_file``.
        """
        if self._is_file_suppressed(content, "SKUEL019"):
            return

        rel_str = str(rel_path).replace("\\", "/")
        if rel_str in self.CREDENTIAL_PLUMBING_FILES or rel_str.endswith("scripts/lint_skuel.py"):
            return

        shape_re = re.compile(self.CREDENTIAL_SHAPE_RE)
        # Match the three call forms in one pass. Group 1 captures the key for
        # os.getenv / os.environ.get; group 2 captures the key for os.environ[K].
        call_re = re.compile(
            r"""os\.(?:getenv|environ\.get)\s*\(\s*['"]([A-Z_][A-Z_0-9]*)['"]"""
            r"""|os\.environ\s*\[\s*['"]([A-Z_][A-Z_0-9]*)['"]\s*\]"""
        )

        in_docstring = False
        docstring_delim: str | None = None

        for line_num, line in enumerate(lines, start=1):
            stripped = line.strip()

            # Track docstring boundaries (skip doc examples)
            for delim in ('"""', "'''"):
                count = stripped.count(delim)
                if count >= 2:
                    pass
                elif count == 1:
                    if not in_docstring:
                        in_docstring = True
                        docstring_delim = delim
                    elif docstring_delim == delim:
                        in_docstring = False
                        docstring_delim = None

            if in_docstring:
                continue
            if stripped.startswith("#"):
                continue
            if self._is_line_suppressed(line, "SKUEL019"):
                continue

            for match in call_re.finditer(line):
                key = match.group(1) or match.group(2)
                if not key:
                    continue

                in_catalog = key in self.CREDENTIAL_CATALOG
                shape_match = bool(shape_re.search(key))

                if not in_catalog and not shape_match:
                    continue

                severity = Severity.ERROR if in_catalog else Severity.WARNING
                if in_catalog:
                    message = (
                        f"Credential `{key}` read via env — must go through "
                        f"`get_credential()` so SKUEL_CREDENTIAL_BACKEND is honored"
                    )
                else:
                    message = (
                        f"`{key}` looks credential-shaped — read it via "
                        f"`get_credential()` and add it to the catalog if needed"
                    )

                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=match.start(),
                        severity=severity,
                        rule_id="SKUEL019",
                        message=message,
                        suggestion=(
                            f"from core.config.credential_store import get_credential\n"
                            f'    value = get_credential("{key}", fallback_to_env=True)'
                        ),
                        line_content=line.strip(),
                    )
                )

    # SKUEL035: the one module that may hand out the name `Request` in the route
    # layer, and the module that defines it (its own import is the re-export).
    REQUEST_SOURCE_MODULE: ClassVar[str] = "adapters.inbound.fasthtml_types"
    REQUEST_SOURCE_FILE: ClassVar[str] = "adapters/inbound/fasthtml_types.py"
    # SKUEL035: the module whose name may be bound to a local qualifier
    # (`from adapters.inbound import fasthtml_types [as x]`), and the package it
    # lives in. A qualifier is the door only through one of these bindings —
    # never by spelling, since `import starlette.requests as fasthtml_types`
    # would otherwise pass.
    REQUEST_DOOR_PACKAGE: ClassVar[str] = "adapters.inbound"
    REQUEST_DOOR_LEAF: ClassVar[str] = "fasthtml_types"

    def _string_annotations(self, tree: ast.Module) -> list[ast.Constant]:
        """Every quoted annotation in the module: parameters, returns, AnnAssign."""
        found: list[ast.Constant] = []
        for func in self._nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef):
            if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
                continue  # already true — narrows the join type
            a = func.args
            annotations = [arg.annotation for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs)] + [
                func.returns
            ]
            if a.vararg is not None:
                annotations.append(a.vararg.annotation)
            if a.kwarg is not None:
                annotations.append(a.kwarg.annotation)
            found.extend(
                annotation
                for annotation in annotations
                if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str)
            )
        for assign in self._nodes(tree, ast.AnnAssign):
            annotation = assign.annotation
            if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
                found.append(annotation)
        return found

    def _request_door_qualifiers(self, tree: ast.Module) -> set[str]:
        """The local dotted names that resolve to the ``fasthtml_types`` module.

        ``import adapters.inbound.fasthtml_types`` binds the full dotted path;
        ``import adapters.inbound.fasthtml_types as ft`` binds ``ft``;
        ``from adapters.inbound import fasthtml_types [as ft]`` binds the leaf or
        the alias. Any other import binds a name that is NOT the door, whatever
        it is called.
        """
        door: set[str] = set()
        for plain in self._nodes(tree, ast.Import):
            for alias in plain.names:
                if alias.name == self.REQUEST_SOURCE_MODULE:
                    door.add(alias.asname or alias.name)
        for from_import in self._nodes(tree, ast.ImportFrom):
            if from_import.module != self.REQUEST_DOOR_PACKAGE:
                continue
            for alias in from_import.names:
                if alias.name == self.REQUEST_DOOR_LEAF:
                    door.add(alias.asname or alias.name)
        return door

    def _check_request_import_source(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL035 [ERROR]: ``Request`` comes from ``adapters.inbound.fasthtml_types``.

        Two shapes, each at its own line: ``from <other> import Request`` (any
        alias list containing the name), and an attribute-qualified
        ``<base>.Request`` whose base is not the door — the spelling a module
        import (``import starlette.requests``) enables, which SKUEL020 accepts
        as an annotation. The re-export module itself is exempt — its import
        IS the one door.
        """
        if rel_path.as_posix() == self.REQUEST_SOURCE_FILE:
            return
        if self._is_file_suppressed(content, "SKUEL035"):
            return
        if "Request" not in content or tree is None:
            return
        found: list[tuple[int, int, str]] = []
        for node in self._nodes(tree, ast.ImportFrom):
            if node.module == self.REQUEST_SOURCE_MODULE:
                continue
            for alias in node.names:
                if alias.name != "Request":
                    continue
                # The alias's own position: in a parenthesised import the name
                # sits on its own line, which is where a suppression is written.
                found.append((alias.lineno, alias.col_offset, f"imported from `{node.module}`"))
        door = self._request_door_qualifiers(tree)
        for attr in self._nodes(tree, ast.Attribute):
            if attr.attr != "Request":
                continue
            base = self._dotted_name(attr.value)
            if base is None or base in door:
                continue
            found.append((attr.lineno, attr.col_offset, f"reached as `{base}.Request`"))
        # A string annotation is the same expression behind quotes — SKUEL020
        # accepts "starlette.requests.Request" as a forward reference, and ruff's
        # UP037 leaves a DOTTED quoted annotation alone — so it is parsed and
        # walked like the bare one, reported at the string's line.
        for constant in self._string_annotations(tree):
            if not isinstance(constant.value, str):
                continue  # already true — _string_annotations only yields strings
            try:
                inner = ast.parse(constant.value.strip(), mode="eval")
            except SyntaxError:
                continue
            for attr in self._nodes(inner, ast.Attribute):
                if attr.attr != "Request":
                    continue
                base = self._dotted_name(attr.value)
                if base is None or base in door:
                    continue
                found.append((constant.lineno, constant.col_offset, f'reached as "{base}.Request"'))
        for line_num, col, how in found:
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL035"):
                continue
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=col,
                    severity=Severity.ERROR,
                    rule_id="SKUEL035",
                    message=(
                        f"`Request` {how} — the route layer's one spelling is "
                        f"`{self.REQUEST_SOURCE_MODULE}`"
                    ),
                    suggestion=f"from {self.REQUEST_SOURCE_MODULE} import Request",
                    line_content=line.strip(),
                )
            )

    # SKUEL036: the decorators that authenticate, fetch the caller and inject it
    # as `current_user` (adapters/inbound/auth/roles.py).
    ROLE_GATE_DECORATORS: ClassVar[frozenset[str]] = frozenset(
        {"require_role", "require_admin", "require_teacher"}
    )
    SESSION_AUTH_CALL: ClassVar[str] = "require_authenticated_user"

    def _from_import_bindings(self, tree: ast.Module) -> dict[str, str]:
        """``from m import a as b`` → ``{"b": "a"}`` for every from-import in the module."""
        bound: dict[str, str] = {}
        for node in self._nodes(tree, ast.ImportFrom):
            for alias in node.names:
                bound[alias.asname or alias.name] = alias.name
        return bound

    @staticmethod
    def _decorator_base_name(dec: ast.expr) -> str | None:
        """``@name``, ``@name(...)``, ``@mod.name(...)`` → ``name``."""
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name):
            return target.id
        if isinstance(target, ast.Attribute):
            return target.attr
        return None

    def _check_role_gated_reauth(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL036 [ERROR]: a role-gated handler never calls ``require_authenticated_user``.

        Flags each call inside a function carrying a role decorator, at the call
        line. Nested functions are walked with their enclosing handler; a helper
        defined inside a gated handler is gated too.
        """
        if self._is_file_suppressed(content, "SKUEL036"):
            return
        if tree is None:
            return
        # A name is what its import bound it to, not what it is called: a
        # decorator imported `as gated` is still the gate, and a local name that
        # an import bound to something else is not.
        bound = self._from_import_bindings(tree)
        if not any(
            bound.get(n, n) == self.SESSION_AUTH_CALL for n in {*bound, self.SESSION_AUTH_CALL}
        ):
            return
        for func in self._nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef):
            if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
                continue  # already true — narrows the join type
            names = {
                bound.get(name, name)
                for d in func.decorator_list
                if (name := self._decorator_base_name(d)) is not None
            }
            if not names & self.ROLE_GATE_DECORATORS:
                continue
            for node in ast.walk(func):
                if not isinstance(node, ast.Call):
                    continue
                called = self._decorator_base_name(node)
                if called is None or bound.get(called, called) != self.SESSION_AUTH_CALL:
                    continue
                line_num = node.lineno
                line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
                if self._is_line_suppressed(line, "SKUEL036"):
                    continue
                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=node.col_offset,
                        severity=Severity.ERROR,
                        rule_id="SKUEL036",
                        message=(
                            f"Role-gated handler `{func.name}` calls "
                            f"`{self.SESSION_AUTH_CALL}` — the decorator already "
                            "authenticated and injected the caller as `current_user`"
                        ),
                        suggestion="user_uid = UserUID(current_user.uid), or delete the call",
                        line_content=line.strip(),
                    )
                )

    @staticmethod
    def _call_argument(node: ast.Call, position: int, keyword: str) -> ast.expr | None:
        """The argument bound to ``keyword`` — positional ``position`` or ``keyword=``."""
        if len(node.args) > position:
            return node.args[position]
        return next((kw.value for kw in node.keywords if kw.arg == keyword), None)

    @staticmethod
    def _literal_text(expr: ast.expr) -> str | None:
        """A string literal's text, or an f-string's literal parts joined; else None."""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return expr.value
        if isinstance(expr, ast.JoinedStr):
            return "".join(
                part.value
                for part in expr.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
        return None

    def _not_found_resource_defect(self, resource: ast.expr) -> str | None:
        """Why ``resource`` is not a resource NAME, or None when it is one."""
        if isinstance(resource, ast.JoinedStr):
            return "an f-string"
        if isinstance(resource, ast.Call):
            return "a call"
        if isinstance(resource, ast.BinOp):
            return "a built string"
        text = self._literal_text(resource)
        if text is not None and "found" in text.lower():
            return "a sentence"
        return None

    def _check_not_found_resource_shape(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL037 [ERROR]: ``Errors.not_found`` takes a resource NAME, not a sentence.

        Flags a ``resource`` that is an f-string, a call, a built string or a
        literal containing "found", and an ``identifier`` whose literal text
        contains "not found". ``Errors`` is resolved through the module's
        from-import bindings, so an alias is still the factory.
        """
        if tree is None:
            return
        if self._is_file_suppressed(content, "SKUEL037"):
            return
        bound = self._from_import_bindings(tree)
        for node in self._nodes(tree, ast.Call):
            func = node.func
            if not (
                isinstance(func, ast.Attribute)
                and func.attr == "not_found"
                and isinstance(func.value, ast.Name)
                and bound.get(func.value.id, func.value.id) == "Errors"
            ):
                continue
            resource = self._call_argument(node, 0, "resource")
            identifier = self._call_argument(node, 1, "identifier")
            defect = self._not_found_resource_defect(resource) if resource is not None else None
            if defect is not None:
                message = f"Errors.not_found resource is {defect} — pass the resource NAME"
            else:
                id_text = self._literal_text(identifier) if identifier is not None else None
                if id_text is None or "not found" not in id_text.lower():
                    continue
                message = "Errors.not_found identifier is a sentence — pass the lookup key"
            line_num = node.lineno
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL037"):
                continue
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL037",
                    message=message,
                    suggestion=(
                        'Errors.not_found("Task", uid) — put the diagnosis in reason=, '
                        "which never reaches the client"
                    ),
                    line_content=line.strip(),
                )
            )

    def _datetime_bindings(self, tree: ast.Module) -> tuple[dict[str, str], set[str]]:
        """The local names bound to ``date`` / ``datetime``, each with its class, and to the module."""
        classes: dict[str, str] = {}
        modules: set[str] = set()
        for node in self._nodes(tree, ast.ImportFrom):
            if node.module == "datetime":
                for alias in node.names:
                    if alias.name in self.CLOCK_READS:
                        classes[alias.asname or alias.name] = alias.name
        for statement in self._nodes(tree, ast.Import):
            for alias in statement.names:
                if alias.name == "datetime":
                    modules.add(alias.asname or "datetime")
        return classes, modules

    def _check_uncalled_clock_reads(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL038 [ERROR]: no ``datetime.now`` or ``date.today`` handed on uncalled.

        Ruff's ``DTZ`` flags a naive call and sees nothing in
        ``default_factory=datetime.now``. Flags each ``CLOCK_READS`` attribute of
        a name the module bound to one of the two classes that is not the function
        of a call — a call is ``DTZ``'s.
        """
        if tree is None or "datetime" not in content:
            return
        if self._is_file_suppressed(content, "SKUEL038"):
            return
        classes, modules = self._datetime_bindings(tree)
        called = {id(call.func) for call in self._nodes(tree, ast.Call)}
        for node in self._nodes(tree, ast.Attribute):
            owner: str | None = None
            if isinstance(node.value, ast.Name):
                owner = classes.get(node.value.id)
            elif (
                isinstance(node.value, ast.Attribute)
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id in modules
            ):
                owner = node.value.attr
            if (
                owner is None
                or node.attr not in self.CLOCK_READS.get(owner, frozenset())
                or id(node) in called
            ):
                continue
            line_num = node.lineno
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL038"):
                continue
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL038",
                    message=f"{owner}.{node.attr} handed on uncalled reads the process's clock",
                    suggestion=(
                        "now_utc (core.utils.timestamp_helpers) for the present moment; "
                        "today_in_current_zone (core.utils.zone_context) for today"
                    ),
                    line_content=line.strip(),
                )
            )

    # SKUEL020: decorator attributes that register a route on `app`/`rt`.
    # `ws`/`websocket` are deliberately absent: FastHTML websocket handlers receive
    # a `ws` connection, not a `request`, so the "Missing required field: request"
    # 400 this rule guards cannot bite them.
    ROUTE_DECORATOR_ATTRS: ClassVar[frozenset[str]] = frozenset(
        {"route", "get", "post", "put", "delete", "patch"}
    )
    ROUTE_DECORATOR_BASES: ClassVar[frozenset[str]] = frozenset({"app", "rt"})

    # SKUEL020: the only annotations that resolve to a real Starlette ``Request``.
    # The codebase canonically uses the bare ``Request`` Name (re-exported from
    # ``adapters.inbound.fasthtml_types``); the qualified spellings below are the
    # only other forms that name the same class. An arbitrary ``*.Request`` (e.g.
    # the `requests` HTTP library's ``requests.Request``, or a local class shadowing
    # the name) is NOT a FastHTML request and would 400 — so it must be flagged, not
    # exempted (this mirrors the SKUEL022 base-pinning fix: don't accept a loose tail
    # match). An unusual-but-valid alias produces a safe, suppressible false-positive.
    VALID_REQUEST_QUALNAMES: ClassVar[frozenset[str]] = frozenset(
        {
            "Request",  # canonical bare Name (re-exported via fasthtml_types)
            "starlette.requests.Request",  # fully-qualified Starlette
            "fasthtml_types.Request",  # module-qualified local alias
            "adapters.inbound.fasthtml_types.Request",  # fully-qualified local alias
        }
    )

    @staticmethod
    def _dotted_name(node: ast.expr) -> str | None:
        """Return the dotted path of a Name/Attribute chain (``a.b.C``), else None.

        ``Name('Request')`` -> ``"Request"``; ``Attribute(Attribute(Name('a'),'b'),'C')``
        -> ``"a.b.C"``. Returns None for any other expression (subscript, call, ...).
        """
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            base = SkuelLinter._dotted_name(node.value)
            return f"{base}.{node.attr}" if base is not None else None
        return None

    @staticmethod
    def _is_route_decorator(dec: ast.expr) -> bool:
        """True if ``dec`` registers a FastHTML route.

        Matches ``@rt`` / ``@rt(...)`` (Name ``rt``) and
        ``@app.get`` / ``@rt.post`` / ``@app.route(...)`` etc. (Attribute whose
        method is a routing verb and whose base is ``app`` or ``rt``).
        """
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name):
            return target.id == "rt"
        if isinstance(target, ast.Attribute) and target.attr in SkuelLinter.ROUTE_DECORATOR_ATTRS:
            base = target.value
            return isinstance(base, ast.Name) and base.id in SkuelLinter.ROUTE_DECORATOR_BASES
        return False

    @staticmethod
    def _find_request_arg(func: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.arg | None:
        """Return the parameter named ``request``, or None if absent."""
        a = func.args
        for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs):
            if arg.arg == "request":
                return arg
        return None

    @staticmethod
    def _annotation_is_request(annotation: ast.expr | None) -> bool:
        """True if the annotation is acceptable for a FastHTML ``request`` param.

        Accepts the unannotated case (FastHTML injects the request when there is no
        hint) and any spelling in :data:`VALID_REQUEST_QUALNAMES` — the bare
        ``Request`` Name, the fully-qualified ``starlette.requests.Request``
        Attribute, the ``fasthtml_types`` alias forms, and their string-forward-ref
        equivalents. A loose ``*.Request`` tail match is deliberately rejected: an
        annotation like ``request: foo.Request`` is not a real Starlette Request and
        would 400 at runtime — the exact failure SKUEL020 guards — so it is flagged.
        """
        if annotation is None:
            return True
        if isinstance(annotation, ast.Name | ast.Attribute):
            return SkuelLinter._dotted_name(annotation) in SkuelLinter.VALID_REQUEST_QUALNAMES
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            # String forward-ref, e.g. "Request" or "starlette.requests.Request".
            return annotation.value.strip() in SkuelLinter.VALID_REQUEST_QUALNAMES
        return False

    def _check_request_annotation(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL020 [ERROR]: FastHTML route handlers must annotate ``request: Request``.

        A parameter named ``request`` annotated as anything other than ``Request``
        (e.g. ``request: Any``) makes FastHTML treat ``request`` as a required input
        field and return 400 "Missing required field: request" for every caller —
        before any ``@require_*`` / ``@csrf_protected`` / ``@boundary_handler``
        decorator runs (all use ``@wraps``, preserving the broken inner annotation).
        The route fails closed but is dead. Only a live request surfaces it; mypy,
        ruff, and the Route Security Audit do not.

        AST-based: flags any function decorated with a route decorator (including
        nested ``handler`` defs in factory functions) whose ``request`` parameter
        has a non-``Request`` annotation. Unannotated ``request`` is fine.
        """
        if self._is_file_suppressed(content, "SKUEL020"):
            return

        # Cheap pre-filter: only walk files that actually register routes. Every
        # decorator we match renders as `@rt...` or `@app....` in source.
        if "@rt" not in content and "@app." not in content:
            return

        if tree is None:
            return

        for node in self._nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue  # already true — narrows the join type for _find_request_arg
            if not any(self._is_route_decorator(d) for d in node.decorator_list):
                continue

            request_arg = self._find_request_arg(node)
            if request_arg is None:
                continue
            annotation = request_arg.annotation
            if annotation is None or self._annotation_is_request(annotation):
                continue

            line_num = request_arg.lineno
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL020"):
                continue

            annotation_src = ast.unparse(annotation)
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=request_arg.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL020",
                    message=(
                        f"Route handler `{node.name}` annotates `request: {annotation_src}` — "
                        f"FastHTML 400s 'Missing required field: request' before any gate runs"
                    ),
                    suggestion=(
                        "Change to `request: Request` and add a runtime import "
                        "`from adapters.inbound.fasthtml_types import Request`"
                    ),
                    line_content=line.strip(),
                )
            )

    @staticmethod
    def _locally_assigned_names(fn: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> set:
        """Names REBOUND in ``fn``'s own scope (not params), excluding nested scopes.

        Any assignment to a name makes it function-local for that whole scope (Python
        scoping). So ``def make(): kwargs = {...}; Div(cls=.., **kwargs)`` splats a LOCAL
        dict — a caller's ``cls=`` cannot collide — even though an outer ``**kwargs`` shares
        the name. Collects ``=`` / ``:=`` / augmented / annotated assignments, ``for`` /
        ``with`` / ``except`` targets, import names, and nested ``def``/``class`` names,
        WITHOUT descending into nested function/lambda/class bodies (their assignments are
        their own). Names declared ``global`` / ``nonlocal`` are excluded — they refer
        outward, so they do not shadow.
        """
        nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
        assigned: set[str] = set()
        outward: set[str] = set()

        def add_target(target: ast.AST) -> None:
            for n in ast.walk(target):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    assigned.add(n.id)

        def visit(n: ast.AST) -> None:
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    add_target(t)
            elif isinstance(
                n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.For, ast.AsyncFor)
            ):
                add_target(n.target)
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    if item.optional_vars is not None:
                        add_target(item.optional_vars)
            elif isinstance(n, ast.ExceptHandler):
                if n.name:
                    assigned.add(n.name)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for alias in n.names:
                    assigned.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                outward.update(n.names)
            for child in ast.iter_child_nodes(n):
                if isinstance(child, nested):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        assigned.add(child.name)  # binds the def/class NAME in this scope
                    continue  # but do not descend — its body is its own scope
                visit(child)

        body = fn.body if isinstance(fn.body, list) else [fn.body]  # Lambda body is an expr
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                assigned.add(stmt.name)
                continue
            if isinstance(stmt, ast.Lambda):
                continue
            visit(stmt)
        return assigned - outward

    @classmethod
    def _cls_scope_descriptor(
        cls, fn: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
    ) -> tuple:
        """Describe a function scope for ``**kwargs`` / ``cls=`` resolution.

        Returns ``(fn, kwarg_name, param_names, absorbs_cls, assigned_names)``:
        - ``param_names`` — every parameter the scope binds.
        - ``absorbs_cls`` — True iff the scope has a KEYWORD-PASSABLE ``cls`` param
          (positional-or-keyword or keyword-only; a positional-only ``cls`` does NOT
          absorb a keyword ``cls=`` and is excluded).
        - ``assigned_names`` — names locally rebound in the scope (see
          ``_locally_assigned_names``). Used ONLY for resolution/shadowing: a scope
          binds a name if it is in ``param_names`` OR ``assigned_names``, so a nested
          ``def make(): kwargs = {}; Div(cls=.., **kwargs)`` resolves the splat to
          ``make`` (a local dict), not an outer ``**kwargs``. It is NOT used to clear a
          collision in the ``**kwargs``-owning scope — a conditional/post-splat reassign
          does not sanitize every path (no control-flow domination), mirroring the
          absent ``kwargs.pop("cls")`` exemption.

        The rule resolves a splat NAME to its binding scope (a structural, compile-time
        fact), but does not track a local variable's VALUE — value-flow / alias / taint
        analysis (``attrs = kwargs``, ``dict(kwargs)``) is a documented boundary, since it
        cannot be done soundly without control-flow analysis.
        """
        args = fn.args
        kwarg_name = args.kwarg.arg if args.kwarg else None
        param_names = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
        if args.vararg:
            param_names.add(args.vararg.arg)
        if kwarg_name:
            param_names.add(kwarg_name)
        # A @classmethod's first parameter (conventionally `cls`) is the bound class
        # receiver, NOT a caller-passable style arg — `M(cls="x")` can't bind to it and
        # collides in **kwargs. Exclude it from the absorbing-cls set so the rule still
        # flags `@classmethod def M(cls, **kw): Span(cls="x", **kw)`.
        decorators = getattr(fn, "decorator_list", [])
        is_classmethod = any(
            (isinstance(d, ast.Name) and d.id == "classmethod")
            or (isinstance(d, ast.Attribute) and d.attr == "classmethod")
            for d in decorators
        )
        positional = args.posonlyargs + args.args
        receiver = positional[0].arg if is_classmethod and positional else None
        absorbs_cls = "cls" in {a.arg for a in args.args + args.kwonlyargs if a.arg != receiver}
        return (fn, kwarg_name, param_names, absorbs_cls, cls._locally_assigned_names(fn))

    def _check_cls_kwargs_collision(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL024 [ERROR]: a helper must not hardcode ``cls=`` AND splat ``**kwargs``
        into the same call without an explicit ``cls`` parameter.

        Such a helper raises ``TypeError: got multiple values for keyword argument
        'cls'`` the moment a caller passes ``cls=`` — the value lands in ``**kwargs``
        and collides with the hardcoded keyword. This 500'd /insights via ``SmallText``
        (PR #154). Invisible to mypy/ruff; only a caller passing ``cls=`` surfaces it.

        Scope-resolution model: walk the tree carrying a stack of enclosing function
        scopes. For each call passing both a ``cls=`` keyword and a ``**Name`` splat,
        resolve ``Name`` to the NEAREST enclosing scope that binds it (handles closures —
        a nested ``def``/``lambda`` splatting the outer ``**kwargs`` — and rebinds — an
        inner factory with its OWN ``cls``/``**kwargs``). Flag iff that binding scope's
        bound name is its ``**kwargs`` and it has no keyword-passable ``cls`` param.

        No ``kwargs.pop("cls")`` exemption: proving a pop defuses the splat needs
        control-flow domination (a conditional or post-splat pop does not), and the
        explicit ``cls: str = ""`` parameter is the contract anyway — so pop-based helpers
        are flagged too. Adopt the explicit parameter, or suppress with a reason if a
        sound pop form is genuinely needed.
        """
        if self._is_file_suppressed(content, "SKUEL024"):
            return

        # Cheap pre-filter: a collision needs both a `cls` keyword and a `**` splat to
        # appear at all. Match the bare `cls` substring (NOT `cls=`) so a spaced keyword
        # (`cls = "x"`, valid Python) isn't skipped — the AST check below is the authority.
        if "cls" not in content or "**" not in content:
            return

        if tree is None:
            return

        scope_types = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
        reported: set[int] = set()  # binding-scope ids — one violation per binder

        def resolve_binder(name: str, stack: list[tuple]) -> tuple | None:
            for desc in reversed(stack):  # nearest enclosing scope wins (shadowing)
                if name in desc[2] or name in desc[4]:  # param_names or local assignments
                    return desc
            return None

        def flag(call: ast.Call, binder: tuple) -> None:
            fn, kw_name = binder[0], binder[1]
            if id(fn) in reported:
                return
            line_num = call.lineno
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL024"):
                return  # don't mark reported — another non-suppressed call may still fire
            reported.add(id(fn))
            fn_name = getattr(fn, "name", "<lambda>")
            target = call.func
            target_name = getattr(target, "id", getattr(target, "attr", "the call"))
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=call.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL024",
                    message=(
                        f"`{fn_name}` passes `cls=` and `**{kw_name}` to `{target_name}(...)` "
                        f"with no `cls` parameter — a caller passing `cls=` raises "
                        f"TypeError (multiple values for 'cls')"
                    ),
                    suggestion=(
                        'Add an explicit `cls: str = ""` parameter and merge it: '
                        'cls=f"...base... {cls}".strip()'
                    ),
                    line_content=line.strip(),
                )
            )

        def walk(node: ast.AST, stack: list[tuple]) -> None:
            if isinstance(node, ast.Call) and any(k.arg == "cls" for k in node.keywords):
                for k in node.keywords:
                    if k.arg is None and isinstance(k.value, ast.Name):
                        name = k.value.id
                        binder = resolve_binder(name, stack)
                        # Flag iff the splat NAME is the resolved scope's **kwargs param
                        # and that scope has no keyword-passable cls. This is structural
                        # (compile-time scope binding); the rule does NOT track a local
                        # variable's VALUE. A local reassignment of an owned **kwargs is
                        # not treated as clearing the collision (no control-flow
                        # domination, same as the absent kwargs.pop("cls") exemption);
                        # value-flow / alias / taint cases (attrs = kwargs, dict(kwargs))
                        # are a documented boundary, not chased.
                        if binder and binder[1] == name and not binder[3]:
                            flag(node, binder)
                            break
            child_stack = stack
            if isinstance(node, scope_types):
                child_stack = [*stack, self._cls_scope_descriptor(node)]
            for child in ast.iter_child_nodes(node):
                walk(child, child_stack)

        walk(tree, [])

    # -------------------------------------------------------------------------
    # Authoring AST rules — the "iterate the field, never walk the node" rule.
    #
    # When a rule collects the lines/nodes *inside* a compound statement (``If``,
    # ``Try``, ``For``, ``While``, ``With``, ``FunctionDef``), iterate the specific
    # field (``node.body``) — never ``ast.walk(node)`` on the whole node. ``ast.walk``
    # also descends into the *sibling* fields (``orelse``, ``handlers``, ``finalbody``,
    # a loop's ``else``), which execute at runtime. Walking the whole ``if
    # TYPE_CHECKING:`` node, for example, would sweep its ``else:`` branch into the
    # "type-only, exempt" set and silently bypass SKUEL022 — the exact bug PR #64
    # fixed. Descending *within* ``node.body`` (recursing into nested structures) is
    # correct and expected; it's the jump to a sibling field that leaks.
    # -------------------------------------------------------------------------

    @staticmethod
    def _is_type_checking_test(test: ast.expr) -> bool:
        """True if ``test`` is the ``TYPE_CHECKING`` guard of an ``if`` block.

        Matches ``TYPE_CHECKING`` (Name) and ``typing.TYPE_CHECKING`` (Attribute).
        """
        if isinstance(test, ast.Name):
            return test.id == "TYPE_CHECKING"
        if isinstance(test, ast.Attribute):
            # Only `typing.TYPE_CHECKING`, not an arbitrary `obj.TYPE_CHECKING`
            # (e.g. `settings.TYPE_CHECKING` could be a real runtime flag — exempting
            # imports under it would be a false-negative bypass of SKUEL022).
            return (
                test.attr == "TYPE_CHECKING"
                and isinstance(test.value, ast.Name)
                and test.value.id == "typing"
            )
        return False

    def _collect_runtime_layer_imports(
        self, tree: ast.Module, target: str
    ) -> list[tuple[ast.stmt, str]]:
        """``(node, module)`` for every runtime *target*-package import in *tree*.

        Shared scan behind SKUEL022 (core/→adapters/), SKUEL027 (ui/→adapters/) and
        SKUEL032 (core/→ui/) — the layer scope, suppression, and message live in each
        rule's checker. *target* is the imported top-level package; every other
        behaviour here is layer-agnostic, so a third rule is one more argument, not a
        second walker. Flags imports at module scope AND inside functions (a
        function-local import is the same runtime dependency, deferred past module
        load — the dodge a module-level-only check would miss, and where BOTH of
        SKUEL032's founding violations hid).

        ``TYPE_CHECKING``-only imports are excluded: they never execute, so they cannot
        create a runtime dependency. Only the ``if`` BODY is exempt, never the
        ``else``/``elif`` branch — an import there DOES execute at runtime. Relative
        imports (``level > 0``) are never top-level *target* imports — including
        ``from .adapters import x``, a sibling module that happens to share the name
        (``node.module`` is ``"adapters"`` there but ``level`` is 1).
        """
        type_checking_lines: set[int] = set()
        for branch in self._nodes(tree, ast.If):
            if self._is_type_checking_test(branch.test):
                for stmt in branch.body:
                    for child in ast.walk(stmt):
                        lineno = getattr(child, "lineno", None)
                        if lineno is not None:
                            type_checking_lines.add(lineno)

        found: list[tuple[ast.stmt, str]] = []
        for node in self._nodes(tree, ast.ImportFrom, ast.Import):
            imported_modules: list[str] = []
            if isinstance(node, ast.ImportFrom):
                if node.module and node.level == 0:
                    imported_modules.append(node.module)
            elif isinstance(node, ast.Import):
                imported_modules.extend(alias.name for alias in node.names)

            target_modules = [
                m for m in imported_modules if m == target or m.startswith(f"{target}.")
            ]
            if not target_modules:
                continue
            if node.lineno in type_checking_lines:
                continue  # TYPE_CHECKING-only — cannot create a runtime dependency

            found.append((node, target_modules[0]))
        return found

    def _check_core_imports_adapter(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL022 [ERROR]: a ``core/`` module must not import from ``adapters/``.

        The hexagonal dependency direction is core → adapter (ADR-044). A runtime
        import of an adapter inside ``core/`` inverts it. Scan mechanics (function-local
        imports flagged, TYPE_CHECKING body exempt): ``_collect_runtime_layer_imports``.

        Typing an annotation against a concrete adapter class under
        ``if TYPE_CHECKING:`` is a separate purity concern (SKUEL023), not a layering
        violation.

        Fix: depend on a ``core/ports`` protocol and inject the concrete adapter at the
        composition root (``services_bootstrap/`` or a factory below the boundary).

        Suppress: # skuel-lint: disable=SKUEL022 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL022 -- <reason>
        """
        if self._is_file_suppressed(content, "SKUEL022"):
            return
        # Cheap pre-filter: only walk files that mention adapters at all.
        if "adapters" not in content:
            return

        if tree is None:
            return

        for node, module in self._collect_runtime_layer_imports(tree, "adapters"):
            line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL022"):
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=node.lineno,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL022",
                    message=(
                        f"core/ module imports adapter '{module}' at runtime "
                        f"— wrong dependency direction (core → adapter only, ADR-044)"
                    ),
                    suggestion=(
                        "Depend on a core/ports protocol and inject the concrete adapter "
                        "at the composition root; or move a type-only import under "
                        "`if TYPE_CHECKING:`"
                    ),
                    line_content=line.strip(),
                )
            )

    def _check_ui_imports_adapter(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL027 [ERROR]: a ``ui/`` module must not import from ``adapters/`` at runtime.

        ``ui/`` is pure presentation — routes (``adapters/inbound``) compose UI
        components, never the reverse. Scan mechanics (function-local imports flagged,
        TYPE_CHECKING body exempt): ``_collect_runtime_layer_imports``. A type-only
        ``adapters.inbound.fasthtml_types.Request`` annotation is fine — the Request
        protocol lives at the FastHTML boundary by design.

        Fix: move the shared code inward (``core/utils/`` or ``ui/``) or pass the value
        in from the route; request-derived state flows in via middleware-set ContextVars
        (``core/utils/auth_context.py``, ``core/utils/csrf_token_context.py``).

        Suppress: # skuel-lint: disable=SKUEL027 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL027 -- <reason>
        """
        if self._is_file_suppressed(content, "SKUEL027"):
            return
        # Cheap pre-filter: only walk files that mention adapters at all.
        if "adapters" not in content:
            return

        if tree is None:
            return

        for node, module in self._collect_runtime_layer_imports(tree, "adapters"):
            line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL027"):
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=node.lineno,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL027",
                    message=(
                        f"ui/ module imports adapter '{module}' at runtime "
                        f"— presentation must not depend on the boundary layer "
                        f"(routes compose UI, never the reverse)"
                    ),
                    suggestion=(
                        "Move the shared code inward (core/utils/ or ui/) or pass the "
                        "value in from the route; or move a type-only import under "
                        "`if TYPE_CHECKING:`"
                    ),
                    line_content=line.strip(),
                )
            )

    def _check_core_imports_ui(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL032 [ERROR]: a ``core/`` module must not import from ``ui/`` at runtime.

        SKUEL022's presentation-side twin. ADR-058 § Placement already states the rule in
        prose — a view shape "lives under ``ui/`` (not ``core/services/``) because the
        output is a page context, not a service-layer contract; putting it in ``core/``
        would invert the ``core → ui`` import direction" — but nothing enforced it, and
        the class regrew: commit ``fe3f7a9c2`` relocated ``core/ui/`` to ``ui/`` to
        "remove presentation layer from core domain", and ``core/services/lp_service.py``
        still reached back into ``ui.ui_types`` to *construct* display DTOs (fixed with
        this rule, #839). Scan mechanics (function-local imports flagged, TYPE_CHECKING
        body exempt): ``_collect_runtime_layer_imports``.

        Deliberately NOT extended to ``adapters/inbound/``: a route composing UI
        components is the job it exists to do (the same carve-out SKUEL022 makes).

        HONEST LIMIT: this measures the runtime *import*, not the layering intent.
        Hoisting the import under ``if TYPE_CHECKING:`` satisfies the rule while a
        ``core/`` signature still returns a ``ui/`` type. Green here is not proof the
        inversion was fixed.

        Note there is no ``if "ui" not in content`` pre-filter, unlike the two adapters
        rules: measured on 777 ``core/*.py`` files, ``"adapters"`` is a substring of 75
        (9.7%) but ``"ui"`` is a substring of 655 (84.3%) — it would filter nothing. The
        AST is parsed once per file and shared, so the scan is already cheap.

        Fix: return domain values from the service and build the display type in ``ui/``
        (``core/ports/query_types.py`` row TypedDicts are the established carrier — 9
        ``ui/`` modules already import them); or move a type-only import under
        ``if TYPE_CHECKING:``.

        Suppress: # skuel-lint: disable=SKUEL032 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL032 -- <reason>
        """
        if self._is_file_suppressed(content, "SKUEL032"):
            return

        if tree is None:
            return

        for node, module in self._collect_runtime_layer_imports(tree, "ui"):
            line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL032"):
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=node.lineno,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL032",
                    message=(
                        f"core/ module imports presentation module '{module}' at runtime "
                        f"— wrong dependency direction (ui/ renders what core/ returns, "
                        f"never the reverse; ADR-058)"
                    ),
                    suggestion=(
                        "Return domain values (a core/ports/query_types row TypedDict) and "
                        "build the display type in ui/; or move a type-only import under "
                        "`if TYPE_CHECKING:`"
                    ),
                    line_content=line.strip(),
                )
            )

    # The six Activity Domain update payloads ADR-066 replaced with intents. The rule
    # matches these names exactly, never the ``UpdatePayload`` suffix.
    _DELETED_ACTIVITY_UPDATE_PAYLOADS: frozenset[str] = frozenset(
        {
            "TaskUpdatePayload",
            "GoalUpdatePayload",
            "HabitUpdatePayload",
            "EventUpdatePayload",
            "ChoiceUpdatePayload",
            "PrincipleUpdatePayload",
        }
    )

    def _check_deleted_activity_update_payloads(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL025 [ERROR]: no reference to a deleted Activity Domain ``*UpdatePayload``.

        ADR-066 replaced the six activity ``*UpdatePayload`` TypedDicts with frozen
        ``*UpdateIntent`` dataclasses and the parameterized CRUD base (Phase 7a). The
        old names are gone; reintroducing one rebuilds the abandoned dict write-path
        (One Path Forward). The match is on the six names exactly, not on the suffix.

        Trivially sound + AST-structural: flags an import alias, a bare ``Name``, or an
        ``Attribute`` access whose identifier is one of the six fixed forbidden names.
        No flow analysis — a string literal naming the type (e.g. in a test asserting
        its removal, or in this rule's own metadata) is never a ``Name``/``Attribute``
        node, so it is not flagged.

        Fix: use the domain ``*UpdateIntent`` (`core/models/<domain>/<domain>_update_intent.py`)
        or build it from the request via ``*UpdateRequest.to_intent()``.

        Suppress: # skuel-lint: disable=SKUEL025 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL025 -- <reason>
        """
        if self._is_file_suppressed(content, "SKUEL025"):
            return
        # Cheap pre-filter: the substring must appear at all.
        if "UpdatePayload" not in content:
            return

        if tree is None:
            return

        forbidden = self._DELETED_ACTIVITY_UPDATE_PAYLOADS
        seen: set[tuple[int, str]] = set()
        for node in self._nodes(tree, ast.ImportFrom, ast.Name, ast.Attribute):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in forbidden:
                        # Use the alias's own location, not the `from ... import (` line —
                        # in a parenthesized multi-line import they differ, and an inline
                        # suppression sits on the alias line (Python 3.10+ gives aliases a
                        # lineno; fall back to the statement line if absent).
                        a_line = getattr(alias, "lineno", None) or node.lineno
                        a_col = getattr(alias, "col_offset", None)
                        if a_col is None:
                            a_col = node.col_offset
                        self._flag_deleted_payload(rel_path, lines, a_line, a_col, alias.name, seen)
                continue
            if isinstance(node, ast.Name):
                name: str = node.id
            elif isinstance(node, ast.Attribute):
                name = node.attr
            else:
                continue
            if name not in forbidden:
                continue
            self._flag_deleted_payload(rel_path, lines, node.lineno, node.col_offset, name, seen)

    def _flag_deleted_payload(
        self,
        rel_path: Path,
        lines: list[str],
        lineno: int,
        col: int,
        name: str,
        seen: set[tuple[int, str]],
    ) -> None:
        """Record one SKUEL025 violation, deduped per (line, name), honoring suppression."""
        if (lineno, name) in seen:
            return
        seen.add((lineno, name))
        line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
        if self._is_line_suppressed(line, "SKUEL025"):
            return
        self.result.violations.append(
            Violation(
                file_path=rel_path,
                line_number=lineno,
                column=col,
                severity=Severity.ERROR,
                rule_id="SKUEL025",
                message=(
                    f"'{name}' was deleted by ADR-066 (Phase 7a) — Activity Domain updates "
                    f"use the frozen '{name.replace('UpdatePayload', 'UpdateIntent')}', not a TypedDict"
                ),
                suggestion=(
                    "Use the domain *UpdateIntent (core/models/<domain>/<domain>_update_intent.py) "
                    "or build it from the request via *UpdateRequest.to_intent()"
                ),
                line_content=line.strip(),
            )
        )

    # -------------------------------------------------------------------------
    # SKUEL023 helpers: collect adapter imports, extract bare type names from
    # annotations (including forward-reference strings + Subscript chains).
    # -------------------------------------------------------------------------

    @staticmethod
    def _is_adapter_module(module: str) -> bool:
        """True if ``module`` is ``adapters`` or under ``adapters.*``."""
        return module == "adapters" or module.startswith("adapters.")

    def _flag_aliased_or_module_style_adapter_imports(
        self, rel_path: Path, tree: ast.Module, lines: list[str]
    ) -> None:
        """Emit SKUEL023 violations for adapter imports that take a banned form.

        Tier-4 closure: in core/, an adapter import must be the plain
        ``from adapters.<...> import <Name>`` form. Any of the following are
        violations regardless of whether they are referenced in annotations:

        - ``from adapters... import X as Y`` — local-name aliasing dodges the
          annotation-level suffix check when ``Y`` happens not to end in a
          backend suffix.
        - ``import adapters[.x[.y]] [as Z]`` — module-style import (with or
          without alias) is what lets ``backend: <module>.XBackend`` annotations
          slip past the bare-Name lookup.

        These forms have zero uses in core/ as of rule introduction; banning
        them costs nothing and removes the bypass classes structurally.
        Line-level suppressions are honored via ``# skuel-lint: disable=SKUEL023``.
        """
        for node in self._nodes(tree, ast.ImportFrom, ast.Import):
            if isinstance(node, ast.ImportFrom):
                if not node.module or not self._is_adapter_module(node.module):
                    continue
                line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
                if self._is_line_suppressed(line, "SKUEL023"):
                    continue
                for alias in node.names:
                    if alias.asname is None:
                        continue
                    self.result.violations.append(
                        Violation(
                            file_path=rel_path,
                            line_number=node.lineno,
                            column=node.col_offset,
                            severity=Severity.ERROR,
                            rule_id="SKUEL023",
                            message=(
                                f"core/ aliases adapter import '{alias.name}' "
                                f"as '{alias.asname}' (from '{node.module}') — "
                                f"adapter-import aliasing in core/ is banned "
                                f"(ADR-044); use the plain 'from {node.module} "
                                f"import {alias.name}' form or import the "
                                f"core/ports protocol instead"
                            ),
                            suggestion=(
                                f"Replace with: from {node.module} import "
                                f"{alias.name}. If the alias was hiding the "
                                f"adapter under a non-backend-shaped name to "
                                f"evade the annotation suffix check, the "
                                f"correct fix is to annotate against the "
                                f"core/ports/*Operations protocol."
                            ),
                            line_content=line.strip(),
                        )
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if not self._is_adapter_module(alias.name):
                        continue
                    line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
                    if self._is_line_suppressed(line, "SKUEL023"):
                        continue
                    display = (
                        f"{alias.name} as {alias.asname}"
                        if alias.asname is not None
                        else alias.name
                    )
                    self.result.violations.append(
                        Violation(
                            file_path=rel_path,
                            line_number=node.lineno,
                            column=node.col_offset,
                            severity=Severity.ERROR,
                            rule_id="SKUEL023",
                            message=(
                                f"core/ uses module-style adapter import "
                                f"'import {display}' — module-style imports of "
                                f"adapters in core/ are banned (ADR-044); they "
                                f"enable 'backend: <module>.XBackend' annotations "
                                f"that dodge the boundary"
                            ),
                            suggestion=(
                                f"Use 'from {alias.name} import <Name>' to "
                                f"import the specific class, or — preferably "
                                f"— import the matching core/ports/*Operations "
                                f"protocol and annotate against that."
                            ),
                            line_content=line.strip(),
                        )
                    )

    def _collect_adapter_imports(self, tree: ast.Module) -> dict[str, str]:
        """Read the whole tree (runtime AND TYPE_CHECKING blocks) and return a
        ``{local_name: module_path}`` map for every ``from adapters... import X``
        and ``import adapters...``.

        Both layers are collected because SKUEL023 fires on the *annotation*, not
        the import — even an exempt TYPE_CHECKING-only import of an adapter class
        used as a type annotation is the design coupling we're catching.
        """
        imports: dict[str, str] = {}
        for node in self._nodes(tree, ast.ImportFrom, ast.Import):
            if isinstance(node, ast.ImportFrom):
                if not node.module or not self._is_adapter_module(node.module):
                    continue
                for alias in node.names:
                    local = alias.asname or alias.name
                    imports[local] = node.module
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if self._is_adapter_module(alias.name):
                        local = alias.asname or alias.name.split(".")[0]
                        imports[local] = alias.name
        return imports

    @staticmethod
    def _extract_annotation_refs(annotation: ast.expr) -> list[tuple[str, str]]:
        """Recurse into an annotation expression and return ``(lookup_key, type_name)``
        pairs for every type reference inside it.

        - ``lookup_key`` is what the check loop matches against the
          ``{local_name -> module}`` import map (or the sentinel ``"adapters"``
          for Tier-3 fully-qualified references that bypass the import map).
        - ``type_name`` is the tail used both for the backend-suffix heuristic
          and the violation message.

        For most annotation shapes the two are identical. They diverge for
        ``Attribute`` chains, which is where the two bypass classes live:

        - **Tier 2 — module-style alias.** ``import adapters.x as xb`` plus
          ``backend: xb.XBackend`` parses to ``Attribute(value=Name("xb"),
          attr="XBackend")``. The import map keys on ``xb``, not ``XBackend``;
          walking to the root Name lets the lookup succeed.
        - **Tier 3 — fully-qualified string.** ``backend: "adapters.persistence.
          neo4j.x.XBackend"`` (no import at all) parses through the forward-ref
          path into the same Attribute chain whose root Name is ``adapters``.
          The sentinel ``("adapters", "XBackend")`` lets the check loop flag it
          even though the import map is empty.

        Handles:
        - ``Name("KuBackend")``                            -> ``[("KuBackend", "KuBackend")]``
        - ``Constant("KuBackend")`` (forward reference)    -> parsed via ``ast.parse``
        - ``Subscript`` (``Optional[X]``, ``list[X]``, ...) -> recurse into both halves
        - ``BinOp`` (``X | None`` PEP 604 unions)          -> recurse into both sides
        - ``Attribute`` (``a.b.C``)                        -> root Name as lookup, tail as type
        - ``Tuple`` slices (``Callable[[A, B], C]`` etc.)  -> recurse into each elt
        """
        refs: list[tuple[str, str]] = []
        if isinstance(annotation, ast.Name):
            refs.append((annotation.id, annotation.id))
        elif isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            # Forward reference: parse as an expression and recurse.
            try:
                parsed = ast.parse(annotation.value, mode="eval").body
            except SyntaxError:
                return refs
            refs.extend(SkuelLinter._extract_annotation_refs(parsed))
        elif isinstance(annotation, ast.Subscript):
            refs.extend(SkuelLinter._extract_annotation_refs(annotation.value))
            refs.extend(SkuelLinter._extract_annotation_refs(annotation.slice))
        elif isinstance(annotation, ast.Tuple):
            for elt in annotation.elts:
                refs.extend(SkuelLinter._extract_annotation_refs(elt))
        elif isinstance(annotation, ast.BinOp):
            # PEP 604 unions (X | Y) reach us as BinOp(BitOr) in annotation context.
            refs.extend(SkuelLinter._extract_annotation_refs(annotation.left))
            refs.extend(SkuelLinter._extract_annotation_refs(annotation.right))
        elif isinstance(annotation, ast.Attribute):
            # Walk the value chain to the root Name. The root is what the
            # import map keys on (module alias for Tier 2, sentinel "adapters"
            # for Tier 3); the tail attr is the type name for suffix + reporting.
            root: ast.expr = annotation
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name):
                refs.append((root.id, annotation.attr))
        # Anything else (Call, Lambda, ...) doesn't appear in a sane annotation.
        return refs

    def _check_adapter_type_annotations(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL023 [ERROR]: a ``core/`` module must not type an annotation against a
        concrete adapter class.

        SKUEL022 enforces the runtime import direction (core → adapter banned at
        runtime); it deliberately exempts ``if TYPE_CHECKING:`` blocks because they
        never execute. That exemption is correct at the runtime layer but leaves a
        design-coupling gap: typing ``self.backend: KuBackend`` locks the service to
        the concrete adapter when it should depend on the ``core/ports`` protocol.

        AST-based, fail-closed. Walks runtime AND TYPE_CHECKING imports of
        ``adapters.*`` to build a ``{local_name -> module}`` map. Then walks the
        whole tree looking for type annotations (AnnAssign at any scope,
        FunctionDef arg annotations + return annotations) and flags any annotation
        whose ``(lookup_key, type_name)`` pair matches an adapter reference AND
        whose ``type_name`` ends in a backend-shaped suffix (``Backend`` /
        ``Executor`` / ``Adapter`` / ``Repository`` / ``Client`` / ``Driver``).
        The suffix heuristic excludes enums (e.g. ``QueryOptimizationStrategy``),
        configs, and pure-data adapter exports.

        Four bypass classes closed:
        - **Tier 1** — ``from adapters.x import XB`` + ``backend: XB``: the
          common pattern. ``lookup_key`` is ``XB``, found in the import map.
        - **Tier 2** — ``import adapters.x as xb`` + ``backend: xb.XBackend``:
          module-style alias. Caught at the import site (Tier 4 rule below)
          and also caught at the annotation site by ``_extract_annotation_refs``
          walking the ``Attribute`` chain to the root Name.
        - **Tier 3** — ``backend: "adapters.persistence.neo4j.x.XBackend"``
          (fully-qualified forward-ref string, no import at all). The string
          is parsed as an expression; the resulting ``Attribute`` chain has
          ``Name("adapters")`` at its root. The check treats the literal
          ``"adapters"`` lookup key as an implicit adapter reference so the
          import map can be empty and the violation still fires.
        - **Tier 4** — ``from adapters.x import XBackend as XB`` + ``backend: XB``:
          ImportFrom alias to a non-backend-suffix local name. Closed by the
          import-site rule (see ``_check_aliased_or_module_style_adapter_imports``):
          aliasing adapter imports in core/ — and module-style adapter imports
          — are banned outright, because the practice has no demonstrated
          positive purpose in this codebase (0 uses at rule introduction). The
          annotation-level suffix check is then sound on the only remaining
          form: ``from adapters.<...> import <Name>`` where ``<Name>`` is what
          gets the suffix check.

        No allowlist: every ``core/`` path is checked. The facade allowlist that
        parked KU/PS/LP and then user/insight is gone (SoC arc PRs 6–7, July
        2026) — CLAUDE.md's "Facade IS the contract" is about the route→service
        boundary and never licensed a concrete ``self.backend``. Only the
        ordinary line/file suppression comments can silence this rule now.

        Fix: switch the TYPE_CHECKING import from the adapter to its
        ``core/ports/*Operations`` protocol; switch the annotation to the protocol
        name. The composition-root injection is unchanged — the adapter satisfies
        the protocol structurally.

        Suppress: # skuel-lint: disable=SKUEL023 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL023 -- <reason>
        """
        if self._is_file_suppressed(content, "SKUEL023"):
            return

        # Cheap pre-filter: nothing to flag if the file doesn't even mention adapters.
        if "adapters" not in content:
            return

        if tree is None:
            return

        # ── Import-site rule (Tier 4) ─────────────────────────────────────
        # Aliased ImportFrom (`from adapters... import X as Y`) and any
        # module-style import (`import adapters.x [as Y]`) are banned in core/
        # regardless of the local name. Both create bypass classes for the
        # annotation-level suffix check and have zero demonstrated positive
        # use in this codebase. The only permitted form is the plain
        # ``from adapters.<...> import <Name>``.
        self._flag_aliased_or_module_style_adapter_imports(rel_path, tree, lines)

        adapter_imports = self._collect_adapter_imports(tree)
        # Don't early-return when the import map is empty: Tier-3 fully-qualified
        # references (`backend: "adapters.x.XBackend"`) parse through the
        # forward-ref path and surface as a `("adapters", "XBackend")` ref pair
        # whose lookup key is the literal `"adapters"` sentinel — no import needed.

        # Walk every annotation site and gather (lineno, col, lookup_key, type_name).
        annotation_sites: list[tuple[int, int, str, str]] = []
        for node in self._nodes(tree, ast.AnnAssign, ast.FunctionDef, ast.AsyncFunctionDef):
            if isinstance(node, ast.AnnAssign) and node.annotation is not None:
                for lookup, type_name in self._extract_annotation_refs(node.annotation):
                    annotation_sites.append((node.lineno, node.col_offset, lookup, type_name))
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                # Positional, keyword-only, vararg, kwarg, and posonly args all
                # carry an optional .annotation; the return annotation lives on
                # the FunctionDef itself.
                all_args: list[ast.arg] = []
                all_args.extend(node.args.args)
                all_args.extend(node.args.kwonlyargs)
                all_args.extend(node.args.posonlyargs)
                if node.args.vararg is not None:
                    all_args.append(node.args.vararg)
                if node.args.kwarg is not None:
                    all_args.append(node.args.kwarg)
                for arg in all_args:
                    if arg.annotation is None:
                        continue
                    for lookup, type_name in self._extract_annotation_refs(arg.annotation):
                        annotation_sites.append((arg.lineno, arg.col_offset, lookup, type_name))
                if node.returns is not None:
                    for lookup, type_name in self._extract_annotation_refs(node.returns):
                        annotation_sites.append(
                            (node.returns.lineno, node.returns.col_offset, lookup, type_name)
                        )

        for lineno, col, lookup_key, type_name in annotation_sites:
            # Two resolution paths:
            # - Tier 1/2: lookup_key is a local import name (Name, or Attribute
            #   root for module-style aliases like `xb` in `xb.XBackend`)
            # - Tier 3: lookup_key is the literal sentinel `"adapters"` (root of
            #   a fully-qualified forward-ref like `"adapters.x.XBackend"`),
            #   which is an adapter reference regardless of any import.
            if lookup_key == "adapters":
                module = "adapters.*"
            elif lookup_key in adapter_imports:
                module = adapter_imports[lookup_key]
            else:
                continue
            # Suffix heuristic: only flag backend-shaped names (skip enums/configs).
            if not type_name.endswith(self.SKUEL023_BACKEND_SUFFIXES):
                continue
            line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL023"):
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=lineno,
                    column=col,
                    severity=Severity.ERROR,
                    rule_id="SKUEL023",
                    message=(
                        f"core/ module types annotation against concrete adapter "
                        f"'{type_name}' (from '{module}') — type against the "
                        f"core/ports protocol instead (ADR-044)"
                    ),
                    suggestion=(
                        f"Switch the TYPE_CHECKING import from '{module}' to the "
                        f"matching core/ports/*Operations protocol; annotate against "
                        f"the protocol name. Facades are NOT exempt — 'Facade IS the "
                        f"contract' is about the route→service boundary, not "
                        f"self.backend; see CLAUDE.md '## Protocol-Based Architecture'."
                    ),
                    line_content=line.strip(),
                )
            )

    # =========================================================================
    # SKUEL023 second sub-check: annotation STRENGTH on self.backend
    # =========================================================================

    @staticmethod
    def _collect_any_aliases(tree: ast.Module) -> set[str]:
        """Local names that mean ``typing.Any`` in this module.

        ``from typing import Any as BackendT`` + ``backend: BackendT`` would
        otherwise read as a concrete type and pass. Same bypass class the rule's
        Tier-4 import gate already closes for adapter imports — an alias must not
        buy an exemption the spelled-out form does not get. ``typing.Any`` written
        out needs no entry: ``_extract_annotation_refs`` returns ``Any`` as the
        Attribute chain's tail.

        Collected at **module scope**: a binding inside a function or class body
        is not a module alias, and treating it as one produced a false positive
        (see the inline comment below).

        **Deliberately shallow — do not "complete" it (ruled 2026-08-19, Mike).**
        Two spellings, one pass, no scope model. PR #1095 grew this into a scope
        resolver (PEP 613/695 aliases, alias chains to a fixed point,
        ``typing_extensions``, module/class scoping with shadowing, type-parameter
        bindings) and it was trimmed back deliberately. What that cost, measured:

        - **Zero ``Any`` aliases of ANY spelling exist in ``core/``.** Every
          spelling the resolver covered had no live site behind it.
        - Four of the additions were **false positives** — a blocking ERROR on
          code mypy accepts. On a gate that is worse than a missed spelling, and
          the generality is what produced them.

        So the remaining gaps (a PEP 695 ``type X = Any``, an alias chain, a
        ``typing_extensions`` import) are **known and accepted**. They are
        fail-OPEN — a missed spelling, never a false alarm — and
        ``# skuel-lint: disable=SKUEL023`` is the sanctioned, audited escape for
        anyone deliberately working around the rule. Adding a spelling here means
        re-opening that trade, not closing a hole nobody left open.
        """
        aliases = {"Any"}
        # Module scope, not `ast.walk` — traversed through compound statements
        # (a `if TYPE_CHECKING:` alias counts) but never into a function or class
        # body. `ast.walk` was the #1092 spelling and carried a false positive
        # this trim inherited: a function-local or sibling-class `X = Any`
        # entered the module-wide set and condemned an unrelated class that
        # annotated `backend: X` against a real module-level protocol (Codex,
        # #1096). One line, and it reuses the pruning walk the backend lookups
        # already need — no part of the resolver comes back with it.
        for node in SkuelLinter._walk_pruned(
            tree, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            if isinstance(node, ast.ImportFrom) and node.module == "typing":
                aliases.update(a.asname for a in node.names if a.name == "Any" and a.asname)
            elif isinstance(node, ast.Assign):
                # Module-level `X = Any` (or `X = typing.Any`) re-export.
                value = node.value
                is_any = (isinstance(value, ast.Name) and value.id in aliases) or (
                    isinstance(value, ast.Attribute) and value.attr == "Any"
                )
                if is_any:
                    aliases.update(t.id for t in node.targets if isinstance(t, ast.Name))
        return aliases

    @staticmethod
    def _find_class_body_backend_declaration(cls: ast.ClassDef) -> ast.AnnAssign | None:
        """The lowest-line ``backend: X`` declaration in ``cls``'s own class-body scope.

        Pruned at every scope boundary — ``FunctionDef``, ``AsyncFunctionDef``,
        ``ClassDef`` — which is what makes this *class-body scope* rather than
        "the class subtree". Both exclusions are load-bearing in opposite
        directions:

        - stopping at nested ``ClassDef`` keeps an inner class's declaration off
          its outer class (the false positive Codex caught on the assignment side
          of this rule, #1092);
        - stopping at functions keeps a method-local ``backend: Any = ...`` from
          reading as a class attribute, which is the same mistake mirrored.

        It does NOT stop at compound statements, because those share class-body
        scope: ``if TYPE_CHECKING: backend: Any`` in a class body declares the
        attribute as far as a type checker is concerned, so the rule must see it
        too. Iterating ``cls.body`` directly missed exactly that shape and left a
        silent bypass (Codex, this PR).

        Lowest line number, not traversal order: ``_walk_pruned`` is LIFO, so
        "first found" would not be stable, and the violation is anchored here.
        """
        matches = [
            node
            for node in SkuelLinter._walk_pruned(
                cls, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            )
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "backend"
        ]
        return min(matches, key=lambda n: n.lineno) if matches else None

    @staticmethod
    def _resolve_backend_annotation(
        cls: ast.ClassDef, assign: ast.Assign | ast.AnnAssign
    ) -> ast.expr | None:
        """The annotation governing ``self.backend`` for one class, or None if unannotated.

        Precedence — the middle form is the one a naive attribute-only reader
        misses, and it is the form most services actually use:

        1. ``self.backend: X = ...``     (AnnAssign on the attribute)
        2. class-body ``backend: X``     (the BaseService shape)
        3. RHS is a plain Name matching an ``__init__`` parameter → that param's
           annotation (``def __init__(self, backend: X): self.backend = backend``)
        4. nothing → None (``self.backend = service.backend`` lands here)
        """
        if isinstance(assign, ast.AnnAssign):
            return assign.annotation

        declaration = SkuelLinter._find_class_body_backend_declaration(cls)
        if declaration is not None:
            return declaration.annotation

        if isinstance(assign.value, ast.Name):
            for stmt in cls.body:
                if not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                if stmt.name != "__init__":
                    continue
                args = [
                    *stmt.args.posonlyargs,
                    *stmt.args.args,
                    *stmt.args.kwonlyargs,
                ]
                for arg in args:
                    if arg.arg == assign.value.id and arg.annotation is not None:
                        return arg.annotation
        return None

    def _check_backend_annotation_strength(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL023 [ERROR]: a ``core/`` class that assigns OR declares ``backend`` must
        type it against a ``core/ports`` protocol — ``Any`` and bare-unannotated both
        defeat the boundary.

        The sibling of the adapter-annotation check above. That one asks *which*
        type the annotation names (protocol, not concrete adapter); this one asks
        whether the annotation carries any information at all. Both failures cost
        the same thing: every ``self.backend.<method>()`` in the class goes
        unchecked, so a renamed or deleted backend method reads as green — the
        phantom-method class this codebase has repeatedly found.

        Two triggers, one verdict:

        1. **Assignment** — the class owns the object (``ast.Assign`` /
           ``ast.AnnAssign`` targeting ``self.backend``). Annotation resolved by
           the precedence in ``_resolve_backend_annotation``.
        2. **Declaration-only** (PR-C, 2026-08) — a class-body ``backend: X`` with
           no assignment anywhere in the class: the mixin shape, where the *host*
           constructs the object. The host owning the object never made the mixin's
           calls checkable; ``backend: Any`` there costs exactly what it costs on an
           assigner. Fix: name the host's protocol. This trigger was added only
           after all 27 such sites were clean (#1093, #1094), so it went green with
           zero suppressions.

        A dead declaration — ``backend: Any`` in a class with no ``self.backend``
        call at all — flags too, and the fix is deletion (8 of the 27 were this).
        Deliberate: keying on use rather than on the declaration would make the same
        line legal or illegal depending on lines elsewhere, and would stay silent at
        the moment that actually matters — when someone later adds the first call to
        a declaration that predates it.

        Only ``Any`` can flag on the declaration branch: a class-body ``backend``
        with no annotation is not a declaration at all (it is a bare ``Name``
        expression), so "is unannotated" is reachable only through assignment.

        **Known limitation, deliberate (ruled 2026-08-19, Mike):** ``Any``-alias
        recognition is two spellings deep — an import alias and a module-level
        ``X = Any`` — so a PEP 613 / PEP 695 alias, an alias chain, or a
        ``typing_extensions`` import is not seen. #1095 built all of that and it
        was trimmed back on purpose: zero ``Any`` aliases of any spelling exist
        in ``core/``, and four of the additions turned out to fire on valid code.
        See ``_collect_any_aliases`` for the full measurement. Fail-OPEN, like
        the next one.

        **Known limitation, deliberate (Codex, #1095):** the PEP 484 type-comment
        spelling ``backend = None  # type: Any`` is NOT detected. ``ast.parse``
        only populates ``type_comment`` under ``type_comments=True``, and this
        linter shares ONE parse across every AST rule — under that flag a
        misplaced type comment (``class C:  # type: int``, ``if x:  # type: int``,
        ``return 1  # type: int``, all of which parse fine today) raises
        SyntaxError, and the shared handler turns a SyntaxError into
        ``tree = None``, silently skipping *every* AST rule on that file,
        SKUEL021 and SKUEL022 included. Closing a zero-instance hole in one
        sub-check is not worth a fail-open across the rule set.

        The exposure is bounded and measured: zero non-``type: ignore`` type
        comments exist in ``core/`` + ``adapters/`` + ``ui/``; ruff reports F401
        on the ``Any`` import the form leaves unused, so it needs a ``noqa`` to
        survive the gate at all; and the *assignment* branch is already
        fail-closed on the same spelling (the annotation resolves to nothing →
        "is unannotated" → flags). What is left is a legacy spelling that only
        appears on purpose — and an author working around the rule on purpose has
        a sanctioned, audited one-liner (``# skuel-lint: disable=SKUEL023``). The
        rule's job is the accident and the drift.

        Verdict on the resolved annotation (see ``_resolve_backend_annotation``
        for how it is found):
        - unresolvable → flag (unannotated)
        - any extracted name means ``Any`` → flag. Forward-reference strings are
          parsed, so ``"Any | None"`` is caught alongside bare ``Any``,
          ``Optional[Any]`` and ``list[Any]`` — the reuse of
          ``_extract_annotation_refs`` is deliberate: one parser, not two.
          Local aliases count (``from typing import Any as X``); see
          ``_collect_any_aliases``.
        - otherwise → clean

        TypeVars need no exemption branch: ``backend: B`` on a generic base
        (``BaseService[B, T, U]``, the mixins in core/services/mixins/ that declare
        it, ``BasePlanningService``'s ``BackendT``) extracts the name ``B`` / ``BackendT``,
        which is not ``Any`` and so is already clean. A name-based exemption list
        would also have to avoid special-casing the literal ``B``, which is exactly
        the kind of vacuous branch this codebase deletes.

        Suppress: # skuel-lint: disable=SKUEL023 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL023 -- <reason>
        """
        if tree is None or self._is_file_suppressed(content, "SKUEL023"):
            return

        any_aliases = self._collect_any_aliases(tree)

        for cls in self._nodes(tree, ast.ClassDef):
            assign = self._find_self_backend_assignment(cls)
            declaration = self._find_class_body_backend_declaration(cls) if assign is None else None
            if assign is not None:
                anchor: ast.stmt = assign
                assigns = True
                annotation = self._resolve_backend_annotation(cls, assign)
            elif declaration is not None:
                anchor = declaration
                assigns = False
                annotation = declaration.annotation
            else:
                continue

            if annotation is None:
                verdict = "is unannotated"
            elif any_aliases.intersection(
                name for _lookup, name in self._extract_annotation_refs(annotation)
            ):
                verdict = "is typed `Any`"
            else:
                continue

            lineno = anchor.lineno
            line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL023"):
                continue

            if assigns:
                message = (
                    f"'{cls.name}.backend' {verdict} — type `self.backend` against a "
                    f"core/ports protocol (ADR-044); `Any` and bare-unannotated both "
                    f"defeat the boundary"
                )
                suggestion = (
                    "Declare (or reuse) a `*BackendOperations` protocol in core/ports "
                    "covering exactly the methods this class calls, and annotate the "
                    "__init__ parameter with it. Facades are NOT exempt — 'Facade IS "
                    "the contract' is about the route→service boundary, not "
                    "self.backend; see CLAUDE.md '## Protocol-Based Architecture'."
                )
            else:
                message = (
                    f"'{cls.name}.backend' {verdict} — a declaration-only `backend: Any` "
                    f"leaves every `self.backend.<method>()` in this class unchecked just "
                    f"as completely as an assigned one (ADR-044)"
                )
                suggestion = (
                    "Name the core/ports protocol this mixin's HOST types its backend "
                    "against — resolve the host through the importing module, never by "
                    "bare class name (four different `_AnalyticsMixin` classes exist). "
                    "If the class never reads `self.backend`, the declaration is dead: "
                    "delete the line rather than typing it."
                )

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=lineno,
                    column=anchor.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL023",
                    message=message,
                    suggestion=suggestion,
                    line_content=line.strip(),
                )
            )

    # =========================================================================
    # SKUEL023 third sub-check: backend generic inherited as Any
    # =========================================================================

    def _collect_backend_generic_bases(self, tree: ast.Module) -> set[str]:
        """Local names in this module bound to a ``backend``-declaring generic base.

        Only names imported from the module that actually defines them count, so an
        unrelated class that happens to be called ``BaseService`` cannot be mistaken
        for the real one. Both runtime and ``if TYPE_CHECKING:`` imports are walked —
        a base class can only be used at runtime, but reading both costs nothing and
        removes a shape the reader would otherwise have to reason about.

        Relative imports are resolved by suffix rather than by reconstructing the
        package path: ``from .base_service import BaseService`` and the absolute form
        must agree, and no relative import of these four exists in the tree today.
        """
        names: set[str] = set()
        for node in self._nodes(tree, ast.ImportFrom):
            if node.module is None:
                continue
            for alias in node.names:
                expected = self.SKUEL023_BACKEND_GENERIC_BASES.get(alias.name)
                if expected is None:
                    continue
                if node.module == expected or (
                    node.level > 0 and expected.endswith(f".{node.module}")
                ):
                    names.add(alias.asname or alias.name)
        return names

    @staticmethod
    def _backend_generic_argument(
        base: ast.expr, generic_bases: set[str]
    ) -> tuple[bool, ast.expr | None]:
        """Is ``base`` one of the tracked generics, and what is its FIRST type argument?

        Returns ``(matched, first_argument)``. ``first_argument`` is None for the bare
        form (``class X(BaseService)``), which leaves every parameter implicitly
        ``Any`` — the same hole as writing it out, and the shape two of the five
        Scope D services actually had.

        The *first* argument specifically: every tracked base puts the backend there
        (``BaseService[B, T, U]``, ``BaseAIService[B, T]``,
        ``BaseAnalyticsService[B, T]``, ``BaseRelationshipAnalyticsService[B, T]``,
        ``BasePlanningService[BackendT, EntityT]``).
        """
        if isinstance(base, ast.Name):
            return (base.id in generic_bases, None)
        if isinstance(base, ast.Subscript) and isinstance(base.value, ast.Name):
            if base.value.id not in generic_bases:
                return (False, None)
            arguments = base.slice.elts if isinstance(base.slice, ast.Tuple) else [base.slice]
            return (True, arguments[0] if arguments else None)
        return (False, None)

    def _is_exactly_any(self, expression: ast.expr, any_aliases: set[str]) -> bool:
        """Does ``expression`` name ``Any`` and nothing else?

        Deliberately *exact*, not "contains ``Any`` somewhere". A first argument of
        ``BackendOperations[Any]`` is a properly typed backend whose model parameter
        happens to be loose — a different concern, and one this codebase writes on
        purpose (``BasePlanningService``'s ``BackendT`` is bounded to exactly that).
        A contains-check would report it, which is the over-general matching that
        produced four false positives in #1095. Forward-ref strings and
        ``typing.Any`` both reduce to a single ``Any`` reference here, so they are
        covered; ``Optional[Any]`` is not, and that miss is the intended direction.
        """
        references = self._extract_annotation_refs(expression)
        return len(references) == 1 and references[0][1] in any_aliases

    def _check_inherited_backend_generic(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL023 [ERROR]: a ``core/`` class must not inherit its ``backend`` attribute
        from a generic base parameterised with ``Any``.

        The third and last trigger, and the one that closes the rule. The first two
        ask about a ``backend`` the class writes down — assigned, or declared. This
        one catches the class that writes nothing down at all: it never assigns and
        never declares ``backend``, it *inherits* ``backend: B`` from
        ``BaseService`` / ``BaseAIService`` / ``BaseAnalyticsService`` /
        ``BaseRelationshipAnalyticsService`` / ``BasePlanningService``, and it
        parameterised that ``B`` as ``Any`` — or left the base bare, which means the
        same thing. Every ``self.backend.<method>()``
        in such a class is unchecked exactly as completely as in the other two shapes,
        and neither of them could see it. Five services in ``core/`` were in this
        state (23 unchecked calls); typing them surfaced live defects, including a
        by-UID read that queried the wrong label and could never match.

        **A typed ``__init__`` parameter is not a fix, and this is the trap.**
        ``def __init__(self, backend: SomeOps) -> None: self.backend = backend`` on a
        bare ``BaseService`` reads as fixed and checks nothing: the attribute's
        declared type comes from the base (``backend: B`` = ``Any``), and an
        assignment does not redeclare it. Verified by probe — the calls stay
        unchecked until the base itself is parameterised. Four of the five services
        had precisely this reassuring shape.

        **A class-body redeclaration IS a fix, and is therefore excluded.** A
        subclass that writes its own ``backend: SomeOps`` in its class body does
        narrow the inherited ``Any``, and its calls are checked (probed, same file).
        Flagging it would be a false positive, so this trigger stands down whenever
        ``_find_class_body_backend_declaration`` finds one — and if that declaration
        is itself ``Any``, the declaration trigger already owns it. The two never
        report the same class twice for the same reason.

        Fix: parameterise the base — ``BaseService[RevisedExerciseBackendOperations,
        RevisedExercise]`` — reusing an existing ``core/ports`` protocol where one
        satisfies (probe it; do not assume) and authoring one where none does.

        **Known limitation, deliberate: only the DIRECT base list is read.** A class
        inheriting from a concrete service that is itself ``Base*[Any, …]``, or from a
        module-level alias of one, is not flagged. Resolving that means following
        inheritance across modules, which is the flow analysis this codebase's lint
        rules refuse. Fail-OPEN, like the rest of SKUEL023: a missed spelling, never
        a false alarm on valid code.

        Suppress: # skuel-lint: disable=SKUEL023 -- <reason>
        File-level: # skuel-lint: disable-file=SKUEL023 -- <reason>
        """
        if tree is None or self._is_file_suppressed(content, "SKUEL023"):
            return

        generic_bases = self._collect_backend_generic_bases(tree)
        if not generic_bases:
            return

        any_aliases = self._collect_any_aliases(tree)

        for cls in self._nodes(tree, ast.ClassDef):
            # A class-body `backend:` declaration overrides the inherited parameter,
            # so the generic no longer governs what the calls are checked against.
            if self._find_class_body_backend_declaration(cls) is not None:
                continue

            for base in cls.bases:
                matched, argument = self._backend_generic_argument(base, generic_bases)
                if not matched:
                    continue
                if argument is None:
                    verdict = (
                        "inherits `backend` from an unparameterised generic base, "
                        "which leaves every type parameter `Any`"
                    )
                elif self._is_exactly_any(argument, any_aliases):
                    verdict = "names `Any` as its backend type parameter"
                else:
                    continue

                line = lines[cls.lineno - 1] if 0 < cls.lineno <= len(lines) else ""
                if self._is_line_suppressed(line, "SKUEL023"):
                    break

                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=cls.lineno,
                        column=cls.col_offset,
                        severity=Severity.ERROR,
                        rule_id="SKUEL023",
                        message=(
                            f"'{cls.name}' {verdict} — every `self.backend.<method>()` "
                            f"in this class is unchecked (ADR-044)"
                        ),
                        suggestion=(
                            "Parameterise the base with the core/ports protocol this "
                            "service's backend satisfies, e.g. "
                            "`BaseService[GroupBackendOperations, Group]`. Annotating "
                            "the __init__ parameter is NOT enough — the attribute's "
                            "declared type comes from the base, and an assignment does "
                            "not redeclare it. Probe satisfiability before naming a "
                            "protocol (`x: SomeOps = TheBackend(...)` + mypy); verify "
                            "you are naming the BACKEND layer, not a same-rooted "
                            "route-facing `*Operations` protocol."
                        ),
                        line_content=line.strip(),
                    )
                )
                break

    @staticmethod
    def _walk_pruned(node: ast.AST, stop: tuple[type[ast.AST], ...]) -> Iterator[ast.AST]:
        """Every node under ``node``, not descending into any node in ``stop``.

        ``ast.walk`` has no pruning, and both SKUEL023 backend lookups need it —
        for different boundaries. Pruning by node type rather than by enumerating
        ``body``/``orelse``/``handlers``/``finalbody`` means compound statements
        (``if``, ``try``, ``with``, ``match``) are traversed without listing their
        fields, so a new statement form cannot silently open a hole.
        """
        stack: list[ast.AST] = list(ast.iter_child_nodes(node))
        while stack:
            child = stack.pop()
            if isinstance(child, stop):
                continue
            yield child
            stack.extend(ast.iter_child_nodes(child))

    @staticmethod
    def _walk_own_body(cls: ast.ClassDef) -> Iterator[ast.AST]:
        """Every node under ``cls`` EXCEPT those inside a nested class.

        ``ast.walk`` descends into nested ``ClassDef`` nodes, which would credit
        an inner class's ``self.backend = backend`` to its outer class — and the
        outer class, having no ``__init__`` and no class-body ``backend:``, would
        then be reported unannotated. A nested class owns its own assignment and
        is visited in its own right by the caller's ClassDef loop.
        """
        return SkuelLinter._walk_pruned(cls, (ast.ClassDef,))

    @staticmethod
    def _find_self_backend_assignment(cls: ast.ClassDef) -> ast.Assign | ast.AnnAssign | None:
        """The first ``self.backend = ...`` / ``self.backend: X = ...`` owned by ``cls``."""
        for node in SkuelLinter._walk_own_body(cls):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr == "backend"
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        return node
            elif isinstance(node, ast.AnnAssign):
                target = node.target
                if (
                    isinstance(target, ast.Attribute)
                    and target.attr == "backend"
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    return node
        return None

    # =========================================================================
    def _check_result_fail_expect_error(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL028 [ERROR]: Use Result.fail(result) to propagate, not .expect_error().

        AST-based: flags a ``Result.fail(...)`` call whose argument expression
        contains an ``.expect_error()`` call anywhere in its subtree — the direct
        unwrap/re-wrap, conditional-expression forms, and category-flattening
        wraps like ``Errors.database(op, str(result.expect_error()))`` alike.
        ``.expect_error()`` outside a ``Result.fail(...)`` argument (logging,
        branching on category) is the sanctioned READ use and is not flagged.

        Suppressible: `# skuel-lint: disable=SKUEL028 -- <reason>`.
        """
        if tree is None:
            return
        if self._is_file_suppressed(content, "SKUEL028"):
            return

        for node in self._nodes(tree, ast.Call):
            if not (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "fail"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "Result"
            ):
                continue

            # Positional AND keyword arguments — Result.fail(error=r.expect_error())
            # is the same bypass shape (Codex P2 on #678).
            arg_exprs = [*node.args, *(kw.value for kw in node.keywords)]
            unwrap = next(
                (
                    sub
                    for arg in arg_exprs
                    for sub in ast.walk(arg)
                    if isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "expect_error"
                ),
                None,
            )
            if unwrap is None:
                continue

            line_num = unwrap.lineno
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL028"):
                continue
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=unwrap.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL028",
                    message="Result.fail(...expect_error()) - use Result.fail(result)",
                    suggestion=(
                        "Propagate with Result.fail(result); "
                        ".expect_error() is for reading the error only"
                    ),
                    line_content=line.strip(),
                )
            )

    # SKUEL034: expressions that only re-spell the uid, unwrapped before the
    # name test so `"x" in uid.lower().strip()` reads the same as `"x" in uid`.
    UID_CASE_UNWRAP_METHODS: ClassVar[frozenset[str]] = frozenset(
        {
            "lower",
            "upper",
            "casefold",
            "title",
            "capitalize",
            "swapcase",
            "strip",
            "lstrip",
            "rstrip",
            "removeprefix",
            "removesuffix",
            "replace",
        }
    )

    # SKUEL034: calls that SERIALIZE their argument. `str(uids)` turns a
    # collection back into one string, so `in` against it is a substring test
    # again — the plural exemption below must not survive the conversion.
    UID_SERIALIZER_FUNCS: ClassVar[frozenset[str]] = frozenset({"str", "repr", "ascii", "format"})

    # SKUEL034: the METHOD spellings of the same rendering. Their receiver is
    # the template/separator, so the uid lives in the ARGUMENTS.
    UID_SERIALIZER_METHODS: ClassVar[frozenset[str]] = frozenset(
        {"format", "format_map", "join", "dumps", "pformat"}
    )

    # SKUEL034: calls that RESHAPE a collection without changing what is in it.
    # `", ".join(sorted(ku_uids))` renders the same uids `join(ku_uids)` would.
    # Deliberately an allowlist: `join(get_titles(ku_uids))` renders titles, so
    # "any call taking a uid argument" would be a false positive.
    # EAGER: these materialise, so rendering the result renders the contents.
    UID_EAGER_TRANSFORMS: ClassVar[frozenset[str]] = frozenset(
        {"sorted", "list", "set", "tuple", "frozenset"}
    )

    # LAZY: `repr(reversed(uids))` renders `<list_reverseiterator ...>`, not the
    # uids — so like a generator, these count only where something iterates them.
    UID_LAZY_TRANSFORMS: ClassVar[frozenset[str]] = frozenset(
        {"reversed", "map", "filter", "enumerate", "zip"}
    )

    UID_CONTAINER_TRANSFORMS: ClassVar[frozenset[str]] = UID_EAGER_TRANSFORMS | UID_LAZY_TRANSFORMS

    # Mapping views: `d.values()` exposes what `d` holds, and rendering the view
    # renders it. Zero-argument calls only, so an unrelated `.items(x)` method is
    # not mistaken for one.
    UID_MAPPING_VIEWS: ClassVar[frozenset[str]] = frozenset({"keys", "values", "items"})

    # SKUEL034: recursion bound for the rendered-operand expansion. Deep enough
    # that no realistic nesting reaches it, finite so a pathological literal
    # cannot make the linter walk forever.
    MAX_RENDER_EXPANSION_DEPTH: ClassVar[int] = 8

    @staticmethod
    def _format_template_fields(template: str) -> tuple[set[int], set[str]] | None:
        """Positional indices and keyword names a format template RENDERS.

        `"constant".format(uid)` renders nothing, and
        `"{name}".format(name="x", other=uid)` renders only `name` — flagging
        either would be a false positive on an ERROR rule, which blocks CI
        (Codex, #1194). Returns None when the template will not parse, and the
        caller then falls back to scanning every argument.
        """
        positional: set[int] = set()
        keywords: set[str] = set()
        auto_index = 0
        # A format spec can itself hold fields (`"{:{width}}"`), and the top-level
        # parse does not descend into them.
        pending = [template]
        try:
            while pending:
                for _, field_name, spec, _ in string.Formatter().parse(pending.pop()):
                    if spec:
                        pending.append(spec)
                    if field_name is None:
                        continue
                    base = re.split(r"[.\[]", field_name, maxsplit=1)[0]
                    if base == "":
                        positional.add(auto_index)
                        auto_index += 1
                    elif base.isdigit():
                        positional.add(int(base))
                    else:
                        keywords.add(base)
        except ValueError, IndexError:
            return None
        return positional, keywords

    @staticmethod
    def _percent_template_fields(template: str) -> set[str] | None:
        """Mapping keys a `%`-format template renders. None means "do not narrow".

        A `%` template has THREE outcomes, and collapsing any two of them is a
        bug (Codex, #1194):

        - Named conversions — `"%(title)s"` — render only those keys, so a
          mapping's other entries are inert and must not be flagged.
        - A POSITIONAL conversion — `"%s" % {"a": uid}` — consumes the mapping
          whole and renders uid spelling with it. Returns None: do not narrow.
        - NO conversion at all — `"%%(unused)s"`, where `%%` is a literal
          percent — renders nothing from the operand. Returns an empty set:
          narrow to nothing.
        """
        # Drop the escapes first, or `%%(unused)s` reads as an active field.
        literal_free = template.replace("%%", "")
        names = {match.group(1) for match in re.finditer(r"%\(([^)]*)\)", literal_free)}
        if names:
            return names
        positional = re.sub(r"%\([^)]*\)", "", literal_free)
        return None if "%" in positional else set()

    @classmethod
    def _expand_rendered_once(
        cls,
        node: ast.expr,
        allowed_keys: set[str] | None = None,
        *,
        dict_keys: bool = True,
        dict_values: bool = True,
        consumes_iterator: bool = False,
    ) -> tuple[list[ast.expr], bool]:
        """ONE level of what a container contributes, and whether it CONSUMES.

        The second element says whether the returned children sit in an
        iterating position — which is what decides if a generator among them
        renders its elements or its own repr.

        Callers want `_expand_rendered_container`, which applies this repeatedly.
        `allowed_keys` narrows a mapping to the fields its template actually
        renders; a non-literal key is kept, because it cannot be matched against
        the template and dropping it could hide a real value.
        """
        if isinstance(node, ast.List | ast.Tuple | ast.Set):
            return list(node.elts), False
        # A comprehension is MATERIALISED, so rendering it renders its elements.
        if isinstance(node, ast.ListComp | ast.SetComp):
            return cls._comprehension_parts(node), True
        if isinstance(node, ast.DictComp):
            # A dict comprehension that unpacks (`{**m for m in ms}`) has no value: it
            # renders what each mapping `m` renders, under the same key and value filters.
            if node.value is None:
                return cls._expand_rendered_once(
                    node.key,
                    allowed_keys,
                    dict_keys=dict_keys,
                    dict_values=dict_values,
                    consumes_iterator=consumes_iterator,
                )
            parts: list[ast.expr] = []
            if dict_keys:
                parts.append(node.key)
            if dict_values:
                parts.append(node.value)
            return parts, False
        # A GENERATOR is not. `repr(x.uid for x in rows)` renders
        # `<generator object ...>` — no uid spelling reaches the string — so its
        # element counts only where something ITERATES it (Codex, #1194).
        if isinstance(node, ast.GeneratorExp):
            return (cls._comprehension_parts(node), True) if consumes_iterator else ([node], False)
        # A mapping VIEW exposes the receiver's own contents, and rendering the
        # view renders them (`str(d.values())` → `dict_values([...])`). The
        # callee is an Attribute, so the Name-only transform branch below cannot
        # see it (Codex, #1194).
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in SkuelLinter.UID_MAPPING_VIEWS
            and not node.args
        ):
            return [node.func.value], True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            # A transform iterates what it is given, so its arguments ARE
            # consumed. A LAZY one only produces an iterator, so it contributes
            # nothing unless something downstream iterates IT (Codex, #1194).
            if node.func.id in SkuelLinter.UID_EAGER_TRANSFORMS:
                return list(node.args), True
            if node.func.id in SkuelLinter.UID_LAZY_TRANSFORMS:
                return (list(node.args), True) if consumes_iterator else ([node], False)
        if isinstance(node, ast.Dict):
            rendered: list[ast.expr] = []
            for key, value in zip(node.keys, node.values, strict=True):
                # `",".join({"k": uid})` joins the KEYS — the values never reach
                # the string, so expanding them would be a false positive on an
                # ERROR rule (Codex, #1194). `format_map` is the mirror image.
                if dict_keys and key is not None:
                    rendered.append(key)
                if not dict_values or value is None:
                    continue
                if (
                    allowed_keys is not None
                    and isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and key.value not in allowed_keys
                ):
                    continue
                rendered.append(value)
            return rendered, False
        return [node], False

    @staticmethod
    def _comprehension_parts(
        node: ast.ListComp | ast.SetComp | ast.GeneratorExp,
    ) -> list[ast.expr]:
        """What a comprehension renders: its element, and — only for the
        IDENTITY form — the collection it iterates.

        `u for u in ku_uids` renders exactly what rendering `ku_uids` would, and
        the element expression `u` names no uid on its own. But
        `get_title(u) for u in ku_uids` renders TITLES, so expanding the iterable
        unconditionally would be a false positive on an ERROR rule. Only an
        element that IS the loop variable carries the iterable's contents
        through unchanged.
        """
        parts: list[ast.expr] = [node.elt]
        if isinstance(node.elt, ast.Name):
            parts.extend(
                generator.iter
                for generator in node.generators
                if isinstance(generator.target, ast.Name) and generator.target.id == node.elt.id
            )
        return parts

    @classmethod
    def _expand_rendered_container(
        cls,
        node: ast.expr,
        allowed_keys: set[str] | None = None,
        *,
        dict_keys: bool = True,
        dict_values: bool = True,
        consumes_iterator: bool = False,
        _depth: int = 0,
    ) -> list[ast.expr]:
        """Every expression a rendered operand ultimately contributes.

        `", ".join([a_uid, b_uid])` and `"{v}".format_map({"v": uid})` carry the
        value INSIDE a literal, so the operand itself names no uid. Expansion is
        RECURSIVE because the wrappers nest — `", ".join(sorted(set(ku_uids)))`
        is three deep, and a one-level expansion stopped at the first call
        (Codex, #1194). Nesting must not be an escape from an ERROR gate.

        Used only on the rendering path: a bare `"x" in {"a": uid}` is key
        membership, not a substring test, and must keep falling through.

        `allowed_keys` and the dict-part flags describe the OUTERMOST call only —
        they come from that call's template and semantics. Nested containers are
        expanded whole, since nothing narrows them.
        """
        direct, children_consumed = cls._expand_rendered_once(
            node,
            allowed_keys,
            dict_keys=dict_keys,
            dict_values=dict_values,
            consumes_iterator=consumes_iterator,
        )
        if _depth >= cls.MAX_RENDER_EXPANSION_DEPTH or direct == [node]:
            return direct
        return [
            leaf
            for child in direct
            for leaf in cls._expand_rendered_container(
                child, consumes_iterator=children_consumed, _depth=_depth + 1
            )
        ]

    @classmethod
    def _format_template_uid_attribute(cls, template: str) -> str | None:
        """A uid named by a format field's ATTRIBUTE / ITEM path.

        `"{0.entity_uid}".format(record)` and `"{e.knowledge_uid}".format(e=rec)`
        select the uid inside the TEMPLATE; the AST argument only ever names
        `record` / `rec`, so the argument scan cannot see it (Codex, #1194).

        Only the path AFTER the base is read. The base is deliberately left to
        the argument scan, which resolves the value actually passed — more
        accurate than its spelling, and it keeps the rule from firing on
        `"{uid}".format(uid=title)` purely because of a field's name.
        """
        pending = [template]
        try:
            while pending:
                for _, field_name, spec, _ in string.Formatter().parse(pending.pop()):
                    if spec:
                        pending.append(spec)
                    if not field_name:
                        continue
                    for segment in re.split(r"[.\[]", field_name)[1:]:
                        if cls._is_uid_name(segment.rstrip("]")):
                            return segment.rstrip("]")
        except ValueError, IndexError:
            return None
        return None

    @staticmethod
    def _join_separator_is_inert(node: ast.Call) -> bool:
        """True when `sep.join(...)` provably never emits its separator.

        `uid.join(["one"])` produces `"one"` — with fewer than two elements the
        separator lands nowhere, so reading the receiver would be a false
        positive on an ERROR rule (Codex, #1194). Only a LITERAL container can be
        counted statically; anything else is assumed to join two or more.
        """
        if not (isinstance(node.func, ast.Attribute) and node.func.attr == "join"):
            return False
        if len(node.args) != 1:
            return False
        argument = node.args[0]
        if isinstance(argument, ast.List | ast.Tuple | ast.Set):
            # `[*parts]` is ONE ast element that expands to however many `parts`
            # holds, so a starred entry makes the literal dynamically sized and
            # the separator is no longer provably inert (Codex, #1194).
            if any(isinstance(element, ast.Starred) for element in argument.elts):
                return False
            return len(argument.elts) < 2
        return False

    @classmethod
    def _rendered_arguments(cls, node: ast.Call) -> tuple[list[ast.expr], list[ast.keyword]]:
        """The arguments of a rendering call that actually reach its output.

        Only `str.format` on a LITERAL template can be narrowed: its template
        says which fields render, so a surplus argument
        (`"constant".format(uid)`) is genuinely inert and must not be flagged.
        `join` / `dumps` / `pformat` render everything they are given, and a
        non-literal template (`tmpl.format(uid)`) cannot be read statically —
        both keep the full argument list.

        `*args` / `**kwargs` also fall back to the full list: a starred argument
        breaks the positional indexing the template maps onto, so narrowing
        under one would drop real arguments. Falling back over-approximates,
        which is the safe direction for a NARROWING (it can only re-include an
        argument, never hide one).
        """
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "format"):
            return list(node.args), list(node.keywords)
        template_node = func.value
        if not (isinstance(template_node, ast.Constant) and isinstance(template_node.value, str)):
            return list(node.args), list(node.keywords)
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(
            kw.arg is None for kw in node.keywords
        ):
            return list(node.args), list(node.keywords)

        fields = cls._format_template_fields(template_node.value)
        if fields is None:
            return list(node.args), list(node.keywords)
        positional, keywords = fields
        return (
            [arg for index, arg in enumerate(node.args) if index in positional],
            [kw for kw in node.keywords if kw.arg in keywords],
        )

    @classmethod
    def _flatten_string_operands(cls, node: ast.expr) -> list[ast.expr]:
        """Leaves of a chained `+` / `%` expression, tuple elements included.

        `"a:" + "b:" + uid` nests BinOps, so inspecting only the outer node's two
        immediate sides finds neither the string literal nor the uid (Codex,
        #1194). Flattening makes chain length irrelevant.
        """
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
            return cls._flatten_string_operands(node.left) + cls._flatten_string_operands(
                node.right
            )
        if isinstance(node, ast.Tuple):
            return [leaf for elt in node.elts for leaf in cls._flatten_string_operands(elt)]
        return [node]

    @classmethod
    def _resolve_uid_operand(cls, node: ast.expr) -> tuple[str | None, bool]:
        """Identify a membership test's right-hand side: (name, was_serialized).

        Unwraps the case/whitespace re-spellings AND the serializations, in any
        order and any nesting, so the shape is judged on the underlying operand
        rather than on how it was written. `was_serialized` records whether the
        operand reached `in` as a *rendered string* — which is what decides
        whether the singular-only rule applies (see the checker).
        """
        serialized = False
        while True:
            # `*uids` inside a rendering call — the star is not itself a
            # conversion (the enclosing call supplies that), it just wraps the
            # operand the caller is spreading.
            if isinstance(node, ast.Starred):
                node = node.value
                continue
            # `.lower()` / `.strip()` — a re-spelling, not a conversion.
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in cls.UID_CASE_UNWRAP_METHODS
            ):
                node = node.func.value
                continue
            # `str(x)` / `repr(x)` / `format(x)` — a conversion. All three take
            # the value FIRST, and two of them have a legitimate two-argument
            # overload (`format(uid, ">30")`, `str(b, "utf-8")`), so the arity
            # test is a range: pinning it at 1 left `"tech" in format(uid, ">30")`
            # — still a substring test on uid spelling — walking past the rule
            # (Codex, #1194).
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in cls.UID_SERIALIZER_FUNCS
                and 1 <= len(node.args) <= 2
            ):
                serialized = True
                node = node.args[0]
                continue
            # METHOD-style rendering: `"{}".format(uid)`, `", ".join(uids)`.
            # `node.func` is an Attribute here, so the builtin gate above cannot
            # see these — `"tech" in "{}".format(knowledge_uid)` walked past an
            # earlier cut for exactly that reason (Codex, #1194). Both spellings
            # render EVERY argument into the result, and `format` accepts
            # several plus keywords (`"{a}".format(a=uid)`), so scan them all
            # rather than assuming the value sits at position 0.
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in cls.UID_SERIALIZER_METHODS
            ):
                template = node.func.value
                if (
                    node.func.attr in {"format", "format_map"}
                    and isinstance(template, ast.Constant)
                    and isinstance(template.value, str)
                ):
                    templated = cls._format_template_uid_attribute(template.value)
                    if templated is not None:
                        return templated, True
                # `format_map`'s mapping is narrowed by the same template read
                # `format`'s arguments are, so a value the template never renders
                # is not flagged.
                allowed_keys: set[str] | None = None
                if (
                    node.func.attr == "format_map"
                    and isinstance(template, ast.Constant)
                    and isinstance(template.value, str)
                ):
                    parsed = cls._format_template_fields(template.value)
                    if parsed is not None:
                        allowed_keys = parsed[1]
                # The RECEIVER is rendered too: `uid.format()` returns the
                # uid's own text, and `uid.join(parts)` puts it between them.
                # A module receiver (`json.dumps`) simply resolves to no uid.
                receiver_name, _ = cls._resolve_uid_operand(template)
                if cls._is_uid_name(receiver_name) and not cls._join_separator_is_inert(node):
                    return receiver_name, True
                args, keywords = cls._rendered_arguments(node)
                # What a mapping ARGUMENT contributes depends on the call:
                # `join` iterates keys, `format_map` looks values up by key, and
                # `format`/`dumps`/`pformat` render the mapping whole.
                method = node.func.attr
                for arg in [*args, *(kw.value for kw in keywords)]:
                    for candidate in cls._expand_rendered_container(
                        arg,
                        allowed_keys,
                        dict_keys=method != "format_map",
                        dict_values=method != "join",
                        consumes_iterator=method == "join",
                    ):
                        inner, _ = cls._resolve_uid_operand(candidate)
                        if cls._is_uid_name(inner):
                            return inner, True
                return None, True
            # LANGUAGE-LEVEL string construction: `"%s" % uid`, `"ku:" + uid`.
            # Gated on one side being a string literal, which is what makes the
            # result a string at all — WITHOUT that gate `"x" in (uids_a +
            # uids_b)` (list concatenation, then ordinary membership) would be
            # flagged, and `%` on numbers is modulo, not formatting.
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
                # Flattened, so `"a:" + "b:" + uid` and `"%s/%s" % (a_uid, b_uid)`
                # are the same shape as the two-leaf case.
                leaves = cls._flatten_string_operands(node)
                if not any(
                    (isinstance(leaf, ast.Constant) and isinstance(leaf.value, str))
                    or isinstance(leaf, ast.JoinedStr)
                    for leaf in leaves
                ):
                    break
                # Leaves go through the container expansion too, so the
                # mapping form `"%(u)s" % {"u": uid}` is read like `format_map`.
                percent_keys: set[str] | None = None
                if (
                    isinstance(node.op, ast.Mod)
                    and isinstance(node.left, ast.Constant)
                    and isinstance(node.left.value, str)
                ):
                    percent_keys = cls._percent_template_fields(node.left.value)
                for leaf in leaves:
                    for candidate in cls._expand_rendered_container(
                        leaf, percent_keys, dict_keys=percent_keys is None
                    ):
                        inner, _ = cls._resolve_uid_operand(candidate)
                        if cls._is_uid_name(inner):
                            return inner, True
                return None, True
            break

        # A serialized CONTAINER literal: `str([uid])`, `repr((uid,))`,
        # `str(sorted(ku_uids))`. The builtin unwrap above leaves the container
        # itself as the operand, which names no uid — the same expansion the
        # method path does is needed here (Codex, #1194).
        if serialized:
            for candidate in cls._expand_rendered_container(node):
                if candidate is node:
                    continue
                inner, _ = cls._resolve_uid_operand(candidate)
                if cls._is_uid_name(inner):
                    return inner, True

        # VALUE-SELECTING expressions: `uid if record else ""` and the very
        # common `uid or ""`. Either yields one of its branches, so a uid in any
        # branch reaches the comparison. Each branch is judged by the SAME
        # singular/serialized rule, so `ku_uids if c else []` — a collection
        # either way — stays ordinary membership.
        branches: list[ast.expr] = []
        if isinstance(node, ast.IfExp):
            branches = [node.body, node.orelse]
        elif isinstance(node, ast.BoolOp):
            branches = list(node.values)
        for branch in branches:
            inner, branch_serialized = cls._resolve_uid_operand(branch)
            # The ENCLOSING serialization counts too: inside `str(uids if c else
            # [])` the plural branch is rendered, so dropping the outer state
            # would reject it (Codex, #1194).
            if cls._is_singular_uid_name(inner) or (
                (serialized or branch_serialized) and cls._is_uid_name(inner)
            ):
                return inner, serialized or branch_serialized

        # f-string: `"x" in f"{uids}"` renders exactly as `str(uids)` does.
        if isinstance(node, ast.JoinedStr):
            for value in node.values:
                if not isinstance(value, ast.FormattedValue):
                    continue
                # `f"{[entity_uid]}"` renders a container inline, so the
                # formatted value needs the same expansion an argument gets.
                for candidate in cls._expand_rendered_container(value.value):
                    inner, _ = cls._resolve_uid_operand(candidate)
                    if cls._is_uid_name(inner):
                        return inner, True
            return None, True

        if isinstance(node, ast.Name):
            return node.id, serialized
        if isinstance(node, ast.Attribute):
            return node.attr, serialized
        return None, serialized

    @staticmethod
    def _is_singular_uid_name(name: str | None) -> bool:
        """True for a name holding ONE uid string, false for a collection.

        `uid` / `*_uid` are the singular forms; `uids` / `*_uids` fail the
        `_uid` suffix test structurally, which is what keeps the rule off
        `"ku_x" in ku_uids` — membership in a collection, not a substring test.
        """
        return name is not None and (name == "uid" or name.endswith("_uid"))

    @classmethod
    def _is_uid_name(cls, name: str | None) -> bool:
        """True for a name holding a uid OR a collection of them.

        Used only on the SERIALIZED path, where the singular/plural distinction
        has been erased by the conversion: `"programming" in str(mastered_uids)`
        reads uid spelling exactly as `"programming" in uid` does.
        """
        return cls._is_singular_uid_name(name) or (
            name is not None and (name == "uids" or name.endswith("_uids"))
        )

    def _check_uid_substring_sniff(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL034 [ERROR]: entity kind comes from label/entity_type/edge, never a uid.

        AST-based: flags `"literal" in <uid>` and `"literal" not in <uid>` where
        the operand names a SINGULAR uid, including through a `.lower()`-style
        unwrap. Deliberately does NOT cover `uid.startswith(...)` or
        `uid.split(...)[i]` — judging those needs to know what the branch does
        with the answer (see RULE_DOCS["SKUEL034"]).

        Suppressible: `# skuel-lint: disable=SKUEL034 -- <reason>`.
        """
        if tree is None:
            return
        if self._is_file_suppressed(content, "SKUEL034"):
            return

        for node in self._nodes(tree, ast.Compare):
            # EVERY leg of a chain is evaluated, so `"tech" in uid == other` runs
            # the same membership test a lone `in` does (Codex, #1194). Each leg's
            # left side is the previous comparator.
            for index, operator in enumerate(node.ops):
                if not isinstance(operator, (ast.In, ast.NotIn)):
                    continue
                left = node.left if index == 0 else node.comparators[index - 1]
                if not (isinstance(left, ast.Constant) and isinstance(left.value, str)):
                    continue
                operand, serialized = self._resolve_uid_operand(node.comparators[index])
                # A serialized collection is a string again, so the plural
                # exemption does not survive it; a bare operand must be singular
                # to be a substring test at all.
                if serialized:
                    if not self._is_uid_name(operand):
                        continue
                elif not self._is_singular_uid_name(operand):
                    continue

                # Anchor the report at the OPERAND: on a wrapped comparison the
                # Compare node starts at the string literal, which is not the
                # line a reader needs to look at (Codex, #1194).
                operand_node = node.comparators[index]
                line_num = operand_node.lineno
                line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
                span_start = node.lineno
                span_end = node.end_lineno or span_start
                # Real comment tokens only: a multi-line comparison can carry
                # its suppression on any of its lines, and a raw line scan would
                # let a string containing the marker suppress the rule reading
                # it. Fetched here, not before the loop — tokenizing is the
                # rule's whole cost on the files with no candidate at all, which
                # is nearly every file (memoized per file, like SKUEL033).
                comment_lines = self._comment_lines(content)
                if any(
                    self._is_line_suppressed(comment_lines[lineno], "SKUEL034")
                    for lineno in range(span_start, span_end + 1)
                    if lineno in comment_lines
                ):
                    continue
                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=node.col_offset,
                        severity=Severity.ERROR,
                        rule_id="SKUEL034",
                        message=(
                            f"Substring test {left.value!r} against "
                            f"{'serialized ' if serialized else ''}uid "
                            f"`{operand}` - UID spelling is provenance, not type"
                        ),
                        suggestion=(
                            "Read the field that carries the fact (entity_type, label, "
                            "sel_category, or the edge) - ADR-013 never-sniff"
                        ),
                        line_content=line.strip(),
                        # So SKUEL026's audit agrees a comment anywhere on a
                        # wrapped comparison is USED.
                        suppression_span=(span_start, span_end),
                    )
                )

    # SKUEL030: migrations are the one persistence path that SHOULD name retired
    # vocabulary — a rename migration must reference what it is renaming away.
    SKUEL030_EXCLUDED_PREFIXES: ClassVar[tuple[str, ...]] = ("scripts/migrations",)

    # SKUEL030 baseline — (file, name) pairs of KNOWN FINDINGS: reads against
    # vocabulary nothing writes, so the query silently returns zero rows today.
    # Baselined rather than registered because registering them would bless the
    # bug — the fix is to repoint or delete the reader, which changes query
    # semantics and belongs in its own PR.
    #
    # EMPTY: every known finding is resolved.
    #
    # Entries are (file, name) pairs, NOT bare names — scoping to the file that
    # already has the finding keeps a NEW bad name elsewhere failing (Codex P2 on
    # #732). File-level, not line-level, to avoid churn. SHRINKING list, never
    # growing. Full triage: docs/patterns/CYPHER_VOCABULARY_FINDINGS.md
    SKUEL030_BASELINE: ClassVar[frozenset[tuple[str, str]]] = frozenset()

    def _check_cypher_vocabulary(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL030 [WARNING]: Unregistered relationship type / node label /
        ``entity_type`` value in Cypher.

        Neo4j silently matches zero rows against a label, a relationship type or
        an ``entity_type`` value that does not exist, so a typo below the boundary
        is invisible until a feature is quietly empty in production. Every name
        written in persistence Cypher is checked against ``RelationshipName`` /
        ``NeoLabel`` / ``EntityType`` — the enums that declare the graph vocabulary.

        Vocabulary only: a plain ``[:OWNS]`` literal is fine. This rule does NOT
        require SKUEL013-style interpolation below the boundary — it reads the NAME,
        never the syntax around it.

        AST-based and docstring-aware (same inert-string model as SKUEL001/021), so
        illustrative Cypher in prose is skipped. f-strings are flattened whole before
        scanning, and names touching an interpolation are skipped as unresolvable.

        Suppressible: `# skuel-lint: disable=SKUEL030 -- <reason>`.
        """
        if tree is None:
            return
        if self._is_file_suppressed(content, "SKUEL030"):
            return

        vocabulary = load_vocabulary()
        inert_ids = self._inert_ids_for(tree)
        part_ids = fstring_part_ids(self._nodes(tree, ast.JoinedStr))
        reported: set[tuple[int, str]] = set()

        for node in self._nodes(tree, ast.JoinedStr, ast.Constant):
            if isinstance(node, ast.JoinedStr):
                fragment = render_fstring(node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                # Inert = docstring/example block. Part = a torn f-string
                # fragment already covered by its parent JoinedStr.
                if id(node) in inert_ids or id(node) in part_ids:
                    continue
                fragment = node.value
            else:
                continue

            # `scanning_fragment_at` is diagnostics-only and a no-op unless
            # `scripts/cypher_scan_diagnostics.py` is recording; it gives the
            # scanner's own dropped-span report an absolute file line to point at.
            with scanning_fragment_at(node.lineno):
                unregistered = unregistered_names(fragment, vocabulary)
            for name in unregistered:
                if (rel_path.as_posix(), name.value) in self.SKUEL030_BASELINE:
                    continue
                line_num = node.lineno + name.line_offset
                if (line_num, name.value) in reported:
                    continue
                reported.add((line_num, name.value))
                line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
                if self._is_line_suppressed(line, "SKUEL030"):
                    continue
                enum_name = vocabulary.enum_for(name.kind)
                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=node.col_offset,
                        severity=Severity.WARNING,
                        rule_id="SKUEL030",
                        message=(
                            f"Cypher {name.kind.value} '{name.value}' is not a {enum_name} member"
                        ),
                        suggestion=(
                            f"Register '{name.value}' in {enum_name}, or fix the "
                            "name — Neo4j matches zero rows on an unknown "
                            f"{name.kind.value} instead of erroring"
                        ),
                        line_content=line.strip(),
                    )
                )

        self._check_python_edge_lists(rel_path, lines, tree, vocabulary, inert_ids)

    def _check_python_edge_lists(
        self,
        rel_path: Path,
        lines: list[str],
        tree: ast.Module,
        vocabulary: Vocabulary,
        inert_ids: set[int],
    ) -> None:
        """SKUEL030, second position: edge names held in PYTHON, not Cypher.

        The Cypher scanner reads string literals that look like Cypher. But an
        alternation is just as often assembled from a Python list —
        ``{"practice": ["PRACTICES", "REINFORCES", "APPLIES_KNOWLEDGE"]}`` — or
        from a bare pipe string in a query spec (``"rel_types": "A|B"``). Those
        names never appear inside a Cypher fragment at lint time, so they were
        invisible to the rule while being exactly as load-bearing: the built
        alternation matches only its live arms and the dead ones contribute
        nothing, silently.

        Three such sites surfaced in three consecutive tranches (the two
        ``_INTENT_EDGE_SETS`` entries and ``domain_queries``' ``rel_types``),
        which is what motivated closing this gap.

        Corroboration keeps the false-positive rate at zero: see
        ``unregistered_edge_names``. Same baseline, suppression and severity as
        the Cypher half — this is one rule with two scanners, not two rules.
        """
        reported: set[tuple[int, str]] = set()

        def report(name: str, line_num: int, col: int) -> None:
            if (rel_path.as_posix(), name) in self.SKUEL030_BASELINE:
                return
            if (line_num, name) in reported:
                return
            reported.add((line_num, name))
            line = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
            if self._is_line_suppressed(line, "SKUEL030"):
                return
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=col,
                    severity=Severity.WARNING,
                    rule_id="SKUEL030",
                    message=(
                        f"Python edge list names '{name}', which is not a RelationshipName member"
                    ),
                    suggestion=(
                        f"Register '{name}' in RelationshipName, or fix the name "
                        "— an alternation built from this list matches only its "
                        "live arms, so the dead ones contribute nothing silently"
                    ),
                    line_content=line.strip(),
                )
            )

        for node in self._nodes(tree, ast.List, ast.Tuple, ast.Set, ast.Constant):
            # Position 1: a list/tuple/set literal of bare edge names.
            if isinstance(node, ast.List | ast.Tuple | ast.Set):
                elements = [
                    elt
                    for elt in node.elts
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                ]
                if len(elements) < 2:
                    continue
                by_value: dict[str, ast.Constant] = {}
                for elt in elements:
                    by_value.setdefault(elt.value, elt)
                for bad in unregistered_edge_names(list(by_value), vocabulary):
                    elt = by_value[bad]
                    report(bad, elt.lineno, elt.col_offset)

            # Position 2: a bare `"A|B"` alternation string (query-spec shape).
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in inert_ids:
                    continue
                parts = bare_alternation_parts(node.value)
                if not parts:
                    continue
                for bad in unregistered_edge_names(parts, vocabulary):
                    report(bad, node.lineno, node.col_offset)

    # =========================================================================
    # INFO RULES (visibility only)
    # =========================================================================

    def _check_todo_comments(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL006 [INFO]: Track TODO/FIXME comments for technical debt visibility.

        This rule is informational only - it doesn't block CI but makes
        technical debt visible during code review.
        """
        pattern = r"#.*\b(TODO|FIXME)(?:\(([^)]+)\))?"

        for line_num, line in enumerate(lines, start=1):
            match = re.search(pattern, line)
            if match:
                # Verify the '#' is an actual comment, not inside a string literal
                hash_pos = match.start()
                before_hash = line[:hash_pos]
                quote_count = before_hash.count('"') + before_hash.count("'")
                if quote_count % 2 == 1:
                    continue  # Odd number of quotes = inside a string

                marker = match.group(1)
                category = match.group(2)
                if category:
                    message = f"{marker}({category}) - categorized debt marker"
                    suggestion = f"Category: {category}"
                else:
                    message = f"{marker} comment - uncategorized debt marker"
                    suggestion = (
                        "Add category: TODO(blocked:<reason>), "
                        "TODO(deferred), or TODO(implementable)"
                    )
                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=match.start(),
                        severity=Severity.INFO,
                        rule_id="SKUEL006",
                        message=message,
                        suggestion=suggestion,
                        line_content=line.strip(),
                    )
                )

    def _check_async_without_await(
        self,
        file_path: Path,
        rel_path: Path,
        content: str,
        lines: list[str],
        tree: ast.Module | None,
    ) -> None:
        """
        SKUEL029 [ERROR]: async def whose body never awaits.

        CLAUDE.md async/sync rule: async for I/O, sync for computation. Flags an
        ``async def`` with a real body but no ``await`` / ``async for`` /
        ``async with`` of its own (nested defs' awaits belong to the nested
        function). Trivial bodies — docstring-only, ``pass``, ``...``, a bare
        ``raise`` — are exempt: protocol methods and stubs are declarations.
        Async GENERATORS (an own ``yield``) are exempt too: their ``async def``
        is load-bearing without awaits — sync-ifying breaks ``async for`` callers.
        """
        if self._is_file_suppressed(content, "SKUEL029"):
            return
        if tree is None:
            return

        def own_statements(fn: ast.AsyncFunctionDef) -> list[ast.AST]:
            """Every node in fn's body, without descending into nested defs."""
            found: list[ast.AST] = []
            stack: list[ast.AST] = list(fn.body)
            while stack:
                n = stack.pop()
                found.append(n)
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    stack.extend(ast.iter_child_nodes(n))
            return found

        def is_trivial(fn: ast.AsyncFunctionDef) -> bool:
            body = fn.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                body = body[1:]  # skip docstring
            if not body:
                return True
            if len(body) == 1:
                stmt = body[0]
                if isinstance(stmt, (ast.Pass, ast.Raise)):
                    return True
                if (
                    isinstance(stmt, ast.Expr)
                    and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is ...
                ):
                    return True
            return False

        for node in self._nodes(tree, ast.AsyncFunctionDef):
            if is_trivial(node):
                continue
            # An own yield makes this an ASYNC GENERATOR — `async def` is
            # load-bearing there even without awaits: converting to `def`
            # turns the async iterator into a sync generator and breaks every
            # `async for` caller. Likewise an async comprehension
            # (`[x async for x in ...]`) is ast.comprehension(is_async=1),
            # not ast.AsyncFor (both Codex findings on #678).
            if any(
                isinstance(sub, (ast.Await, ast.AsyncFor, ast.AsyncWith, ast.Yield))
                or (isinstance(sub, ast.comprehension) and sub.is_async)
                for sub in own_statements(node)
            ):
                continue

            # Suppression honored on any line of the (possibly ruff-wrapped)
            # async-def header; the span is recorded so the SKUEL026 audit reads
            # the SAME lines (matches SKUEL005's def-signature handling).
            start = node.lineno
            end = max(start, node.body[0].lineno - 1) if node.body else start
            if any(
                self._is_line_suppressed(lines[i], "SKUEL029")
                for i in range(start - 1, min(end, len(lines)))
            ):
                continue

            line = lines[start - 1] if 0 < start <= len(lines) else ""
            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=start,
                    column=node.col_offset,
                    severity=Severity.ERROR,
                    rule_id="SKUEL029",
                    message=f"async def '{node.name}' never awaits - sync body in async signature",
                    suggestion=(
                        "Make it a plain def (and un-await call sites), or keep async "
                        "only if an interface/protocol requires it"
                    ),
                    line_content=line.strip(),
                    suppression_span=(start, end),
                )
            )

    # =========================================================================
    # AUTO-FIXABLE RULES
    # =========================================================================

    def _check_tuple_defaults(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL009 [WARNING]: Single-element tuple defaults are usually bugs.
        """
        pattern = r":\s*\w+\s*=\s*\(([^)]+),\s*\)"

        for line_num, line in enumerate(lines, start=1):
            stripped = line.strip()

            if stripped.startswith("#") or stripped.startswith('"""') or stripped.startswith("'''"):
                continue
            if "→" in line:
                continue
            if "tuple[" in line.lower() or "Tuple[" in line:
                continue
            if "field(" in line and "default_factory" in line:
                continue

            match = re.search(pattern, line)
            if match:
                value = match.group(1).strip()
                original = f"({value},)"
                fixed = value

                self.result.violations.append(
                    Violation(
                        file_path=rel_path,
                        line_number=line_num,
                        column=line.find(original),
                        severity=Severity.WARNING,
                        rule_id="SKUEL009",
                        message="Single-element tuple default - likely a bug",
                        suggestion=f"Change = ({value},) to = {value}",
                        fix_available=True,
                        original_text=f"= {original}",
                        fixed_text=f"= {fixed}",
                        line_content=line.strip(),
                    )
                )

    def _check_nested_tuple_defaults(
        self, file_path: Path, rel_path: Path, content: str, lines: list[str]
    ) -> None:
        """
        SKUEL010 [WARNING]: Nested empty tuples can't be stored in Neo4j.
        """
        pattern = r"=\s*\(\(\s*\)\s*,\s*\)"

        for match in re.finditer(pattern, content):
            line_num = content[: match.start()].count("\n") + 1
            line = lines[line_num - 1].strip()

            if line.startswith("#") or line.startswith('"""') or line.startswith("'''"):
                continue
            if "→" in line:
                continue

            self.result.violations.append(
                Violation(
                    file_path=rel_path,
                    line_number=line_num,
                    column=0,
                    severity=Severity.WARNING,
                    rule_id="SKUEL010",
                    message="Nested empty tuple - Neo4j can't store nested collections",
                    suggestion="Change ((),) to ()",
                    fix_available=True,
                    original_text="((),)",
                    fixed_text="()",
                    line_content=line,
                )
            )

    # =========================================================================
    # AUTO-FIX
    # =========================================================================

    def apply_fixes(self) -> int:
        """Apply auto-fixes to violations that support it."""
        fixable = [v for v in self.result.violations if v.fix_available]

        if not fixable:
            print("No auto-fixable violations found.")
            return 0

        by_file: dict[Path, list[Violation]] = {}
        for v in fixable:
            full_path = self.root_dir / v.file_path
            if full_path not in by_file:
                by_file[full_path] = []
            by_file[full_path].append(v)

        fixed_count = 0
        for file_path, violations in by_file.items():
            content = file_path.read_text(encoding="utf-8")
            original = content

            for v in sorted(violations, key=lambda x: x.line_number, reverse=True):
                if v.original_text and v.fixed_text:
                    content = content.replace(v.original_text, v.fixed_text, 1)
                    fixed_count += 1

            if content != original:
                file_path.write_text(content, encoding="utf-8")
                rel_path = file_path.relative_to(self.root_dir)
                print(
                    f"{Colors.GREEN}✓{Colors.RESET} Fixed {len(violations)} violation(s) in {rel_path}"
                )

        print(
            f"\n{Colors.GREEN}✓{Colors.RESET} Applied {fixed_count} auto-fixes across {len(by_file)} files"
        )
        return fixed_count

    # =========================================================================
    # REPORTING
    # =========================================================================

    def _print_internal_errors(self) -> None:
        """Print crashed rules under their own heading — never mixed into violations."""
        errors = self.result.internal_errors
        if not errors:
            return
        print(
            f"\n💥 {Colors.RED}{Colors.BOLD}INTERNAL ERRORS: {len(errors)} — a rule crashed, "
            f"so its file went unchecked (fix the linter, not the file){Colors.RESET}"
        )
        print(f"{Colors.DIM}{'-' * 80}{Colors.RESET}")
        for file_path, rule_id, message in errors:
            print(f"  {Colors.CYAN}{file_path}{Colors.RESET}  [{rule_id}]  {message}")
        print()

    def print_report(
        self, strict: bool = False, quiet: bool = False, show_context: bool = False
    ) -> int:
        """
        Print violations report.

        Returns exit code (``LintResult.exit_code``):
            0 - No blocking violations
            1 - Warnings found (only in strict mode)
            2 - Errors or critical violations found, or an internal error (a
                rule crashed — regardless of --strict)
        """
        if not self.result.violations and not self.result.internal_errors:
            if not quiet:
                suppression_note = ""
                if self.result.suppressions:
                    # No violations => no SKUEL026 => every suppression is used.
                    suppression_note = f", {len(self.result.suppressions)} suppressions (all used)"
                print(
                    f"{Colors.GREEN}✅ No SKUEL violations found!{Colors.RESET} "
                    f"({self.result.files_scanned} files scanned in "
                    f"{self.result.scan_time_ms:.0f}ms{suppression_note})"
                )
            return 0

        if quiet:
            # Minimal output for CI
            critical = len(self.result.by_severity(Severity.CRITICAL))
            errors = len(self.result.by_severity(Severity.ERROR))
            warnings = len(self.result.by_severity(Severity.WARNING))
            print(f"SKUEL: {critical} critical, {errors} errors, {warnings} warnings")
            self._print_internal_errors()
            return self.result.exit_code(strict)

        print(f"\n{Colors.BOLD}{'=' * 80}{Colors.RESET}")
        print(f"{Colors.BOLD}SKUEL LINTER{Colors.RESET}")
        print(f"{'=' * 80}")
        print(f"Scanned {self.result.files_scanned} files in {self.result.scan_time_ms:.0f}ms")
        print()

        # Group and print by severity
        for severity in [Severity.CRITICAL, Severity.ERROR, Severity.WARNING, Severity.INFO]:
            violations = self.result.by_severity(severity)
            if not violations:
                continue

            icon, color = {
                Severity.CRITICAL: ("🔴", Colors.RED),
                Severity.ERROR: ("❌", Colors.RED),
                Severity.WARNING: ("⚠️ ", Colors.YELLOW),
                Severity.INFO: ("ℹ️ ", Colors.BLUE),
            }[severity]

            print(
                f"{icon} {color}{Colors.BOLD}{severity.value}: {len(violations)} violation(s){Colors.RESET}"
            )
            print(f"{Colors.DIM}{'-' * 80}{Colors.RESET}")

            # Group by file for better readability
            by_file: dict[Path, list[Violation]] = {}
            for v in violations:
                if v.file_path not in by_file:
                    by_file[v.file_path] = []
                by_file[v.file_path].append(v)

            for file_path, file_violations in sorted(by_file.items()):
                print(f"\n  {Colors.CYAN}{file_path}{Colors.RESET}")
                for v in sorted(file_violations, key=lambda x: x.line_number):
                    fix_tag = f" {Colors.GREEN}[auto-fix]{Colors.RESET}" if v.fix_available else ""
                    print(
                        f"    {Colors.DIM}L{v.line_number}:{v.column}{Colors.RESET} [{v.rule_id}] {v.message}{fix_tag}"
                    )
                    print(f"    {Colors.DIM}💡{Colors.RESET} {v.suggestion}")

                    if show_context and v.line_content:
                        print(f"    {Colors.DIM}│{Colors.RESET} {v.line_content}")

            print()

        self._print_internal_errors()

        # Summary
        print(f"{'=' * 80}")
        print(f"{Colors.BOLD}SUMMARY{Colors.RESET}")
        print(f"{'-' * 80}")

        critical_count = len(self.result.by_severity(Severity.CRITICAL))
        error_count = len(self.result.by_severity(Severity.ERROR))
        warning_count = len(self.result.by_severity(Severity.WARNING))
        info_count = len(self.result.by_severity(Severity.INFO))

        if critical_count:
            print(f"  {Colors.RED}Critical: {critical_count}{Colors.RESET}")
        else:
            print(f"  Critical: {critical_count}")

        if error_count:
            print(f"  {Colors.RED}Errors:   {error_count}{Colors.RESET}")
        else:
            print(f"  Errors:   {error_count}")

        if warning_count:
            print(f"  {Colors.YELLOW}Warnings: {warning_count}{Colors.RESET}")
        else:
            print(f"  Warnings: {warning_count}")

        print(f"  Info:     {info_count}")

        if self.result.internal_errors:
            print(f"  {Colors.RED}Internal: {len(self.result.internal_errors)}{Colors.RESET}")

        # Per-rule breakdown
        rule_counts: dict[str, int] = {}
        rule_severity: dict[str, Severity] = {}
        for v in self.result.violations:
            rule_counts[v.rule_id] = rule_counts.get(v.rule_id, 0) + 1
            if v.rule_id not in rule_severity:
                rule_severity[v.rule_id] = v.severity

        if rule_counts:
            print(f"\n  {Colors.BOLD}By rule:{Colors.RESET}")
            for rule_id in sorted(rule_counts.keys()):
                count = rule_counts[rule_id]
                severity = rule_severity[rule_id]
                color = {
                    Severity.CRITICAL: Colors.RED,
                    Severity.ERROR: Colors.RED,
                    Severity.WARNING: Colors.YELLOW,
                    Severity.INFO: Colors.BLUE,
                }.get(severity, "")
                title = RULE_DOCS.get(rule_id, {}).get("title", "")
                print(
                    f"    {color}{rule_id}{Colors.RESET}: {count}  "
                    f"{Colors.DIM}{title}{Colors.RESET}"
                )

        # Suppression visibility — active exemptions are part of the picture
        if self.result.suppressions:
            used = sum(1 for s in self.result.suppressions if s.used)
            unused = len(self.result.suppressions) - used
            unused_note = f", {Colors.YELLOW}{unused} unused{Colors.RESET}" if unused else ""
            print(
                f"\n  {Colors.BOLD}Suppressions:{Colors.RESET} "
                f"{len(self.result.suppressions)} active ({used} used{unused_note})"
            )
            per_rule: dict[str, int] = {}
            for s in self.result.suppressions:
                if s.used:
                    per_rule[s.rule_id] = per_rule.get(s.rule_id, 0) + 1
            if per_rule:
                breakdown = ", ".join(f"{r}: {n}" for r, n in sorted(per_rule.items()))
                print(f"    {Colors.DIM}used by rule: {breakdown}{Colors.RESET}")

        print(f"\n  {Colors.BOLD}Total:    {len(self.result.violations)}{Colors.RESET}")

        fixable = len([v for v in self.result.violations if v.fix_available])
        if fixable:
            print(
                f"\n{Colors.GREEN}💡 {fixable} violation(s) can be auto-fixed with --fix{Colors.RESET}"
            )

        print(f"{'=' * 80}")

        # Exit code — the one ladder, shared with --json (LintResult.exit_code).
        exit_code = self.result.exit_code(strict)
        if self.result.internal_errors:
            print(
                f"\n{Colors.RED}❌ Internal linter error(s) - the run did not check every "
                f"file; fix the crashing rule{Colors.RESET}"
            )
        elif exit_code == 2:
            print(
                f"\n{Colors.RED}❌ Critical/Error violations found - must fix before merging{Colors.RESET}"
            )
        elif exit_code == 1:
            print(f"\n{Colors.YELLOW}⚠️ Warnings treated as errors (--strict mode){Colors.RESET}")
        elif self.result.has_warning:
            print(f"\n{Colors.YELLOW}⚠️ Warnings found - review before merging{Colors.RESET}")

        return exit_code


@dataclass(frozen=True)
class _LintJob:
    """A parallel sweep's worker side: the linter's constructor arguments, so a
    worker rebuilds a linter identical to the one that sharded the files.

    A frozen dataclass rather than a closure because the job crosses the process
    boundary by pickle — under the ``forkserver`` start method each worker
    re-imports this module and unpickles the job, so it must be a module-level
    type with plain-data fields.
    """

    root_dir: Path
    rules_filter: list[str] | None
    ignore_suppressions: bool

    def lint(self, files: list[Path]) -> tuple[list[Violation], list[tuple[Path, str, str]]]:
        """Lint ``files`` on a fresh linter; return what it found."""
        linter = SkuelLinter(
            self.root_dir,
            rules_filter=self.rules_filter,
            ignore_suppressions=self.ignore_suppressions,
        )
        for file_path in files:
            linter._lint_file(file_path)
        return linter.result.violations, linter.result.internal_errors


def explain_rule(rule_id: str) -> None:
    """Print detailed explanation of a rule."""
    rule_id = rule_id.upper()
    if rule_id not in RULE_DOCS:
        print(f"{Colors.RED}Unknown rule: {rule_id}{Colors.RESET}")
        print(f"\nAvailable rules: {', '.join(sorted(RULE_DOCS.keys()))}")
        sys.exit(1)

    doc = RULE_DOCS[rule_id]

    print(f"\n{Colors.BOLD}{Colors.CYAN}{rule_id}: {doc['title']}{Colors.RESET}")
    print(f"{Colors.DIM}{'─' * 60}{Colors.RESET}")
    print(f"Severity: {doc['severity']}")

    if "autofix" in doc:
        print(f"{Colors.GREEN}Auto-fixable: {doc['autofix']}{Colors.RESET}")

    print(f"\n{doc['description']}")

    if "good" in doc:
        print(f"\n{Colors.GREEN}✅ Good:{Colors.RESET}")
        print(f"{Colors.DIM}{doc['good']}{Colors.RESET}")

    if "bad" in doc:
        print(f"\n{Colors.RED}❌ Bad:{Colors.RESET}")
        print(f"{Colors.DIM}{doc['bad']}{Colors.RESET}")

    print()


def list_rules() -> None:
    """List all available rules."""
    print(f"\n{Colors.BOLD}Available SKUEL Rules:{Colors.RESET}")
    print(f"{Colors.DIM}{'─' * 60}{Colors.RESET}\n")

    for rule_id in sorted(RULE_DOCS.keys()):
        doc = RULE_DOCS[rule_id]
        severity_color = {
            "CRITICAL": Colors.RED,
            "ERROR": Colors.RED,
            "WARNING": Colors.YELLOW,
            "INFO": Colors.BLUE,
        }.get(doc["severity"], "")
        autofix = " [auto-fix]" if "autofix" in doc else ""
        print(f"  {Colors.CYAN}{rule_id}{Colors.RESET}: {doc['title']}")
        print(
            f"         {severity_color}{doc['severity']}{Colors.RESET}{Colors.GREEN}{autofix}{Colors.RESET}"
        )
        print()


def main() -> None:
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(
        description="SKUEL Unified Linter - architecture and pattern enforcement",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                          # Lint entire project (with code context)
  %(prog)s --changed                # Lint only files changed vs main
  %(prog)s --staged                 # Lint only staged files (pre-commit)
  %(prog)s --file core/services/    # Lint specific directory
  %(prog)s --rule SKUEL003          # Run only specific rule
  %(prog)s --explain SKUEL003       # Show rule documentation
  %(prog)s --fix                    # Auto-fix violations
  %(prog)s --no-context             # Hide code context
  %(prog)s --quiet --strict         # CI/gate mode (warnings fail)
  %(prog)s --jobs 1                 # Serial sweep (debugging a rule)
        """,
    )
    parser.add_argument("--fix", action="store_true", help="Auto-fix violations where possible")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as errors")
    parser.add_argument("--json", action="store_true", help="Output violations as JSON")
    parser.add_argument("--quiet", "-q", action="store_true", help="Minimal output (for CI)")
    parser.add_argument(
        "--context",
        "-c",
        action="store_true",
        help="Show code context (now default; kept for backward compat)",
    )
    parser.add_argument(
        "--no-context", action="store_true", help="Hide code context around violations"
    )
    parser.add_argument(
        "--changed",
        action="store_true",
        help="Lint only files changed vs main branch",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Lint only staged files (ideal for pre-commit)",
    )
    parser.add_argument(
        "--file", "-f", type=str, help="Lint specific file or directory (relative to project root)"
    )
    parser.add_argument(
        "--rule",
        "-r",
        type=str,
        action="append",
        help="Run only specific rule(s). Can be used multiple times.",
    )
    parser.add_argument(
        "--explain", "-e", type=str, help="Explain a specific rule (e.g., --explain SKUEL003)"
    )
    parser.add_argument("--list-rules", action="store_true", help="List all available rules")
    parser.add_argument("--no-color", action="store_true", help="Disable colored output")
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=None,
        help=(
            "Worker processes for the sweep. Default: serial below "
            f"{SkuelLinter.PARALLEL_MIN_FILES} files, else one per CPU up to "
            f"{SkuelLinter.PARALLEL_MAX_WORKERS}; 1 forces a serial run"
        ),
    )
    args = parser.parse_args()

    # Disable colors if requested or not a TTY
    if args.no_color or not sys.stdout.isatty():
        Colors.disable()

    # Validate mutually exclusive file selection flags
    file_flags = sum([bool(args.changed), bool(args.staged), bool(args.file)])
    if file_flags > 1:
        parser.error("--changed, --staged, and --file are mutually exclusive")

    # Handle --explain
    if args.explain:
        explain_rule(args.explain)
        sys.exit(0)

    # Handle --list-rules
    if args.list_rules:
        list_rules()
        sys.exit(0)

    # Find project root
    script_path = Path(__file__).resolve()
    project_root = script_path.parent.parent

    # Resolve git-aware file selection
    changed_files = None
    if args.changed:
        changed_files = SkuelLinter._git_changed_files(project_root, staged_only=False)
        if changed_files is None:
            print(
                f"{Colors.YELLOW}Warning: --changed failed (git unavailable?), "
                f"falling back to full scan{Colors.RESET}",
                file=sys.stderr,
            )
        elif not changed_files:
            print(f"{Colors.GREEN}No changed Python files vs main.{Colors.RESET}")
            sys.exit(0)
    elif args.staged:
        changed_files = SkuelLinter._git_changed_files(project_root, staged_only=True)
        if changed_files is None:
            print(
                f"{Colors.YELLOW}Warning: --staged failed (git unavailable?), "
                f"falling back to full scan{Colors.RESET}",
                file=sys.stderr,
            )
        elif not changed_files:
            print(f"{Colors.GREEN}No staged Python files.{Colors.RESET}")
            sys.exit(0)

    # Run linter
    rules_filter = [r.upper() for r in args.rule] if args.rule else None
    linter = SkuelLinter(
        project_root,
        target_path=args.file,
        rules_filter=rules_filter,
        changed_files=changed_files,
        jobs=args.jobs,
    )
    try:
        linter.lint()
    except FileNotFoundError as exc:
        parser.error(str(exc))

    # Apply fixes if requested
    if args.fix:
        if not args.quiet:
            print()
            print(f"{'=' * 80}")
            print("APPLYING AUTO-FIXES")
            print(f"{'=' * 80}")
            print()
        linter.apply_fixes()

        if not args.quiet:
            print()

        # Re-run to show remaining violations
        linter = SkuelLinter(
            project_root,
            target_path=args.file,
            rules_filter=rules_filter,
            changed_files=changed_files,
            jobs=args.jobs,
        )
        linter.lint()

    # Output
    if args.json:
        import json

        output = {
            "files_scanned": linter.result.files_scanned,
            "scan_time_ms": linter.result.scan_time_ms,
            "violations": [
                {
                    "file": str(v.file_path),
                    "line": v.line_number,
                    "column": v.column,
                    "severity": v.severity.value,
                    "rule_id": v.rule_id,
                    "message": v.message,
                    "suggestion": v.suggestion,
                    "fix_available": v.fix_available,
                    "line_content": v.line_content,
                }
                for v in linter.result.violations
            ],
            "summary": {
                "critical": len(linter.result.by_severity(Severity.CRITICAL)),
                "error": len(linter.result.by_severity(Severity.ERROR)),
                "warning": len(linter.result.by_severity(Severity.WARNING)),
                "info": len(linter.result.by_severity(Severity.INFO)),
                "internal_errors": len(linter.result.internal_errors),
            },
            "internal_errors": [
                {"file": str(file_path), "rule_id": rule_id, "message": message}
                for file_path, rule_id, message in linter.result.internal_errors
            ],
            "suppressions": {
                "total": len(linter.result.suppressions),
                "used": sum(1 for s in linter.result.suppressions if s.used),
                "unused": sum(1 for s in linter.result.suppressions if not s.used),
                "comments": [
                    {
                        "file": str(s.file_path),
                        "line": s.line_number,
                        "rule_id": s.rule_id,
                        "file_level": s.file_level,
                        "used": s.used,
                    }
                    for s in linter.result.suppressions
                ],
            },
        }
        print(json.dumps(output, indent=2))
        # The one severity ladder, shared with print_report — INFO never fails a
        # run; an internal error always does.
        exit_code = linter.result.exit_code(args.strict)
    else:
        show_context = not args.no_context
        exit_code = linter.print_report(
            strict=args.strict, quiet=args.quiet, show_context=show_context
        )

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
