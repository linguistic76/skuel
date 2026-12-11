"""
No Legacy Patterns Test Suite
==============================

Automated guardrail that fails CI if legacy code patterns re-appear.

SKUEL follows "One Path Forward" — no backward compatibility, no legacy wrappers.
This test suite catches legacy drift before it accumulates.

Run: uv run pytest tests/unit/test_no_legacy_patterns.py -v

See: /docs/patterns/linter_rules.md
"""

import ast
import io
import pathlib
import re
import tokenize

import pytest

# ============================================================================
# PATHS
# ============================================================================

APP_ROOT = pathlib.Path(__file__).parent.parent.parent
CORE_DIR = APP_ROOT / "core"
ADAPTERS_DIR = APP_ROOT / "adapters"
ENUMS_DIR = CORE_DIR / "models" / "enums"

# Directories to scan for linter violations
PRODUCTION_DIRS = [CORE_DIR, ADAPTERS_DIR]

# Directories/files to exclude from scanning (tests, scripts, docstrings)
EXCLUDED_PATHS = {"tests", "scripts", "__pycache__", ".pyc"}


# ============================================================================
# HELPERS
# ============================================================================


def _iter_python_files(*dirs: pathlib.Path) -> list[pathlib.Path]:
    """Yield all .py files under given directories, excluding test/script files."""
    files = []
    for directory in dirs:
        if not directory.exists():
            continue
        for py_file in directory.rglob("*.py"):
            parts = py_file.parts
            if any(excluded in parts for excluded in EXCLUDED_PATHS):
                continue
            files.append(py_file)
    return files


def _find_ast_nodes(filepath: pathlib.Path, node_type: type) -> list[tuple[int, ast.AST]]:
    """Parse a file and return all AST nodes of a given type with line numbers."""
    try:
        source = filepath.read_text()
        tree = ast.parse(source)
    except SyntaxError, UnicodeDecodeError:
        return []

    return [
        (getattr(node, "lineno", 0), node) for node in ast.walk(tree) if isinstance(node, node_type)
    ]


def _find_hasattr_calls(filepath: pathlib.Path) -> list[int]:
    """Find hasattr() calls in production code (not in docstrings/comments)."""
    violations = []
    for lineno, node in _find_ast_nodes(filepath, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "hasattr":  # type: ignore[attr-defined]
            violations.append(lineno)
    return violations


def _find_lambda_expressions(filepath: pathlib.Path) -> list[int]:
    """Find lambda expressions in production code."""
    violations = []
    for lineno, _node in _find_ast_nodes(filepath, ast.Lambda):
        violations.append(lineno)
    return violations


# ============================================================================
# TESTS: DEAD CODE GUARDRAILS
# ============================================================================


class TestNoDeadFiles:
    """Ensure deleted dead code stays deleted."""

    def test_no_repository_pattern_files(self) -> None:
        """core/patterns/ was superseded by UniversalNeo4jBackend[T] — must not exist."""
        patterns_dir = CORE_DIR / "patterns"
        assert not patterns_dir.exists(), (
            f"Dead directory still exists: {patterns_dir}\n"
            "The repository pattern was superseded by UniversalNeo4jBackend[T]. Delete it."
        )

    def test_no_personalized_discovery_adapter(self) -> None:
        """PersonalizedKnowledgeDiscoveryAdapter was dead code — must not exist."""
        adapter = ADAPTERS_DIR / "personalized_knowledge_discovery_adapter.py"
        assert not adapter.exists(), (
            f"Dead file still exists: {adapter}\n"
            "PersonalizedKnowledgeDiscoveryAdapter had zero route references. Delete it."
        )

    def test_no_dead_relationship_files(self) -> None:
        """Dead relationship infrastructure files must not exist."""
        rel_dir = CORE_DIR / "infrastructure" / "relationships"
        dead_files = [
            "relationships.py",
            "relationship_base.py",
            "relationship_graph_native.py",
            "relationship_validation.py",
        ]
        for filename in dead_files:
            filepath = rel_dir / filename
            assert not filepath.exists(), (
                f"Dead file still exists: {filepath}\n"
                "This relationship infrastructure file had zero production imports. Delete it."
            )


# ============================================================================
# TESTS: DEAD ENUM VALUES
# ============================================================================


class TestNoLegacyEnumValues:
    """Ensure removed legacy enum values stay removed."""

    def test_no_legacy_neo_labels(self) -> None:
        """NeoLabel.JOURNAL_PROJECT was migrated to Report — must not exist.
        NeoLabel.JOURNAL was removed (label removed from DB by migration).
        """
        from core.models.enums.neo_labels import NeoLabel

        members = [m.name for m in NeoLabel]
        assert "JOURNAL_PROJECT" not in members, "NeoLabel.JOURNAL_PROJECT is removed"
        assert "REPORT_PROJECT" not in members, "NeoLabel.REPORT_PROJECT is removed"
        assert "JOURNAL" not in members, (
            "NeoLabel.JOURNAL is legacy — label removed from DB, use USER_ENTRY"
        )
        assert "JOURNAL_SUBMISSION" not in members, (
            "NeoLabel.JOURNAL_SUBMISSION is legacy — renamed to JE_INPUT"
        )
        assert "JOURNAL_REPORT" not in members, (
            "NeoLabel.JOURNAL_REPORT is legacy — renamed to JE_OUTPUT"
        )

    def test_no_legacy_curriculum_neo_label(self) -> None:
        """NeoLabel.CURRICULUM was renamed to NeoLabel.KU (atomic Knowledge Unit label)."""
        from core.models.enums.neo_labels import NeoLabel

        members = [m.name for m in NeoLabel]
        # NeoLabel.KU is now valid (EntityType.KU → :Ku label in Neo4j)
        assert "KU" in members, "NeoLabel.KU must exist — it's the atomic knowledge unit label"
        assert "CURRICULUM" not in members, "NeoLabel.CURRICULUM was renamed to NeoLabel.KU"

    def test_no_legacy_relationship_name_learning(self) -> None:
        """RelationshipName.LEARNING was replaced by IN_PROGRESS — must not exist."""
        from core.models.relationship_names import RelationshipName

        members = [m.name for m in RelationshipName]
        assert "LEARNING" not in members, "RelationshipName.LEARNING is legacy — use IN_PROGRESS"

    def test_no_legacy_relationship_type_aliases(self) -> None:
        """Legacy RelationshipType aliases must not exist — use canonical names."""
        from core.models.enums.metadata_enums import RelationshipType

        members = [m.name for m in RelationshipType]
        legacy_aliases = {
            "PARENT_CHILD": "PARENT_OF",
            "RELATED": "RELATED_TO",
            "CONFLICTS": "CONFLICTS_WITH",
            "PREREQUISITE": "PREREQUISITE_FOR",
        }
        for alias, canonical in legacy_aliases.items():
            assert alias not in members, (
                f"RelationshipType.{alias} is a legacy alias — use {canonical}"
            )


# ============================================================================
# TESTS: LINTER RULE ENFORCEMENT (AST-based)
# ============================================================================


class TestNoLinterViolations:
    """AST-based enforcement of SKUEL linter rules in production code.

    Uses ratchet pattern: known baseline counts prevent NEW violations from being
    introduced. As violations are fixed, lower the baseline to lock in progress.
    """

    # Ratchet baselines — lower these as violations are fixed
    # Last updated: 2026-09-16
    HASATTR_BASELINE = 0  # All hasattr() violations eliminated
    LAMBDA_BASELINE = 0  # All lambda expressions eliminated (SKUEL012)

    def test_no_hasattr_in_core_services(self) -> None:
        """SKUEL011: Zero hasattr() in core/services/ — the strict zone."""
        violations = [
            f"  {py_file.relative_to(APP_ROOT)}:{lineno}"
            for py_file in _iter_python_files(CORE_DIR / "services")
            for lineno in _find_hasattr_calls(py_file)
        ]

        assert not violations, (
            f"SKUEL011: Found {len(violations)} hasattr() call(s) in core/services/.\n"
            "Use getattr(obj, attr, sentinel) instead.\n" + "\n".join(violations)
        )

    def test_hasattr_ratchet(self) -> None:
        """SKUEL011: hasattr() count must not increase. Lower baseline as you fix them."""
        violations = [
            f"  {py_file.relative_to(APP_ROOT)}:{lineno}"
            for py_file in _iter_python_files(*PRODUCTION_DIRS)
            for lineno in _find_hasattr_calls(py_file)
        ]

        count = len(violations)
        assert count <= self.HASATTR_BASELINE, (
            f"SKUEL011: hasattr() count increased! {count} > baseline {self.HASATTR_BASELINE}.\n"
            "Fix the new violations or (if justified) increase HASATTR_BASELINE.\n"
            + "\n".join(violations)
        )
        if count < self.HASATTR_BASELINE:
            pytest.skip(
                f"Ratchet opportunity: {count} < {self.HASATTR_BASELINE}. "
                f"Lower HASATTR_BASELINE to {count} to lock in progress."
            )

    def test_lambda_ratchet(self) -> None:
        """SKUEL012: lambda count must not increase. Lower baseline as you fix them."""
        violations = [
            f"  {py_file.relative_to(APP_ROOT)}:{lineno}"
            for py_file in _iter_python_files(*PRODUCTION_DIRS)
            for lineno in _find_lambda_expressions(py_file)
        ]

        count = len(violations)
        assert count <= self.LAMBDA_BASELINE, (
            f"SKUEL012: lambda count increased! {count} > baseline {self.LAMBDA_BASELINE}.\n"
            "Fix the new violations or (if justified) increase LAMBDA_BASELINE.\n"
            + "\n".join(violations)
        )
        if count < self.LAMBDA_BASELINE:
            pytest.skip(
                f"Ratchet opportunity: {count} < {self.LAMBDA_BASELINE}. "
                f"Lower LAMBDA_BASELINE to {count} to lock in progress."
            )


# ============================================================================
# TESTS: NO STALE LEGACY MARKERS IN ENUMS
# ============================================================================


class TestNoLegacyMarkers:
    """Ensure enum files don't accumulate 'Legacy' comments."""

    def test_no_legacy_comments_in_enums(self) -> None:
        """Enum files should not contain 'Legacy' comments — aliases should be deleted, not marked.

        Exceptions:
        - neo_labels.py: Legacy comments describe labels retained for backward compat
          during the multi-label migration. These are intentional markers
          for the migration plan, not stale aliases.
        """
        # Files allowed to have "Legacy" comments (migration infrastructure)
        allowed_files = {"neo_labels.py"}

        violations = []
        for py_file in ENUMS_DIR.rglob("*.py"):
            if py_file.name == "__init__.py":
                continue
            if py_file.name in allowed_files:
                continue
            for i, line in enumerate(py_file.read_text().splitlines(), start=1):
                stripped = line.strip()
                # Only flag inline comments (not docstrings or regular code)
                if "#" in stripped and "legacy" in stripped.lower().split("#", 1)[1].lower():
                    violations.append(f"  {py_file.relative_to(APP_ROOT)}:{i}: {stripped}")

        assert not violations, (
            f"Found {len(violations)} 'Legacy' comment(s) in enum files.\n"
            "One Path Forward: delete legacy aliases, don't mark them.\n" + "\n".join(violations)
        )


# ============================================================================
# TESTS: PYTHON 3.14 EXCEPT SYNTAX CONSISTENCY (PEP 758)
# ============================================================================

_FMT_DISABLE_RE = re.compile(r"#\s*fmt:\s*(skip|off)\b", re.IGNORECASE)
_FMT_OFF_RE = re.compile(r"#\s*fmt:\s*off\b", re.IGNORECASE)
_FMT_ON_RE = re.compile(r"#\s*fmt:\s*on\b", re.IGNORECASE)
_FIRST_PARTY_TREES = (
    "core",
    "adapters",
    "ui",
    "services_bootstrap",
    "agent",
    "scripts",
    "tests",
)


def _find_fmt_suppressed_except_lines(source: str) -> list[int]:
    """Return 1-based line numbers where an ``except`` header suppresses Ruff formatting.

    Tracks token streams directly so string literals and prose comments are ignored,
    while single-line ``# fmt: skip``, multiline ``except (\\n...\\n):  # fmt: skip``,
    and ``# fmt: off`` blocks containing an ``except`` clause are all caught.
    """
    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    comments_by_line: dict[int, list[str]] = {}
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            comments_by_line.setdefault(tok.start[0], []).append(tok.string)

    violations: list[int] = []
    in_fmt_off = False
    i = 0
    total = len(tokens)
    while i < total:
        tok = tokens[i]
        if tok.type == tokenize.COMMENT:
            if _FMT_OFF_RE.search(tok.string):
                in_fmt_off = True
            elif _FMT_ON_RE.search(tok.string):
                in_fmt_off = False
            i += 1
            continue

        if tok.type == tokenize.NAME and tok.string == "except":
            start_line = tok.start[0]
            depth = 0
            colon_line = start_line
            header_in_fmt_off = in_fmt_off
            j = i + 1
            while j < total:
                inner = tokens[j]
                if inner.type == tokenize.COMMENT:
                    if _FMT_OFF_RE.search(inner.string):
                        in_fmt_off = True
                        header_in_fmt_off = True
                    elif _FMT_ON_RE.search(inner.string):
                        in_fmt_off = False
                elif inner.type == tokenize.OP:
                    if inner.string in ("(", "[", "{"):
                        depth += 1
                    elif inner.string in (")", "]", "}"):
                        depth = max(0, depth - 1)
                    elif inner.string == ":" and depth == 0:
                        colon_line = inner.start[0]
                        break
                j += 1

            flagged = header_in_fmt_off or any(
                _FMT_DISABLE_RE.search(comment)
                for lineno in range(start_line, colon_line + 1)
                for comment in comments_by_line.get(lineno, ())
            )
            if flagged:
                violations.append(start_line)
            i = j + 1
            continue

        i += 1

    return violations


def _iter_all_first_party_python_files() -> list[pathlib.Path]:
    """Return all tracked first-party Python files under app/."""
    files = sorted(APP_ROOT.glob("*.py"))
    for subdir in _FIRST_PARTY_TREES:
        tree_root = APP_ROOT / subdir
        if not tree_root.exists():
            continue
        for py_file in sorted(tree_root.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            files.append(py_file)
    return files


class TestPython314ExceptConsistency:
    """Enforce consistent Python 3.14 PEP 758 except formatting via Ruff."""

    def test_detector_catches_fmt_suppressed_except_forms(self) -> None:
        """Guardrail detector catches inline, multiline, and fmt:off suppressions."""
        sample = (
            "try:\n"
            "    a = 1\n"
            "except (ValueError, TypeError):  # fmt: skip\n"
            "    pass\n"
            "try:\n"
            "    b = 2\n"
            "except (\n"
            "    ValueError,\n"
            "    KeyError,\n"
            "):  # fmt: skip\n"
            "    pass\n"
            "# fmt: off\n"
            "try:\n"
            "    c = 3\n"
            "except (OSError, RuntimeError):\n"
            "    pass\n"
            "# fmt: on\n"
            'DOC = "except (ValueError, TypeError):  # fmt: skip"\n'
            "try:\n"
            "    d = 4\n"
            "except ValueError, TypeError:\n"
            "    pass\n"
            "try:\n"
            "    e = 5\n"
            "except (ValueError, TypeError) as err:\n"
            "    _ = err\n"
            "try:\n"
            "    f = 6\n"
            "except* (ValueError, TypeError):  # fmt: skip\n"
            "    pass\n"
        )
        assert _find_fmt_suppressed_except_lines(sample) == [3, 7, 15, 29]

    def test_no_fmt_skip_on_except_clauses(self) -> None:
        """Multi-exception ``except`` headers follow Ruff's py314 PEP 758 format without ``# fmt: skip``."""
        violations = [
            f"  {py_file.relative_to(APP_ROOT)}:{lineno}"
            for py_file in _iter_all_first_party_python_files()
            for lineno in _find_fmt_suppressed_except_lines(py_file.read_text(encoding="utf-8"))
        ]
        assert not violations, (
            f"Found {len(violations)} `except` clause(s) carrying `# fmt: skip` / `# fmt: off`.\n"
            "SKUEL targets Python 3.14 (PEP 758); let `ruff format` format multi-exception "
            "`except` clauses consistently without formatter overrides:\n" + "\n".join(violations)
        )
