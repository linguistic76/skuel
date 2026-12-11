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
import os
import pathlib
import re
import subprocess
import sys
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

_FMT_PREFILTER_RE = re.compile(r"fmt:\s*(?:skip|off)|yapf:\s*disable")
_GIT_LOCATION_VARS = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    }
)
_PROBE_SPACES = "   "


def _find_except_header_colons(source: str) -> list[tuple[int, int, int]]:
    """Return ``(except_line, colon_line, colon_col)`` for every ``except`` header in ``source``."""
    headers: list[tuple[int, int, int]] = []
    paren_depth = 0
    except_start: int | None = None
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.NAME and tok.string == "except" and except_start is None:
            except_start = tok.start[0]
        elif except_start is not None and tok.type == tokenize.OP:
            if tok.string in ("(", "[", "{"):
                paren_depth += 1
            elif tok.string in (")", "]", "}"):
                paren_depth = max(0, paren_depth - 1)
            elif tok.string == ":" and paren_depth == 0:
                headers.append((except_start, tok.start[0], tok.start[1]))
                except_start = None
    return headers


def _find_fmt_suppressed_except_lines(source: str, *, filename: str = "core/probe.py") -> list[int]:
    """Return 1-based line numbers where Ruff's formatter suppresses an ``except`` header.

    Uses Ruff itself as the oracle instead of reimplementing its directive parser:
    - Prefilters on ``except`` and directive text so non-candidate files skip tokenization.
    - Injects harmless probe spaces immediately before each ``except`` header's ``:``
      and runs ``ruff format --stdin-filename``.
    - Any handler Ruff formats has the probe spaces stripped; any handler Ruff suppresses
      (via ``# fmt: skip``, ``# fmt: off``, or ``# yapf: disable``) retains them verbatim.
    """
    if "except" not in source or not _FMT_PREFILTER_RE.search(source):
        return []

    headers = _find_except_header_colons(source)
    if not headers:
        return []

    mutated = io.StringIO(source).readlines()
    for _start_line, colon_line, colon_col in reversed(headers):
        idx = colon_line - 1
        line = mutated[idx]
        mutated[idx] = line[:colon_col] + _PROBE_SPACES + line[colon_col:]

    formatted = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", filename],
        input="".join(mutated),
        cwd=APP_ROOT,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout

    fmt_lines = io.StringIO(formatted).readlines()
    fmt_headers = _find_except_header_colons(formatted)
    assert len(fmt_headers) == len(headers), (
        f"Ruff format changed except-handler count in {filename}: {len(headers)} -> {len(fmt_headers)}"
    )
    probe_len = len(_PROBE_SPACES)
    return [
        orig_start
        for (orig_start, _cl, _cc), (_fs, fl, fc) in zip(headers, fmt_headers, strict=True)
        if fc >= probe_len and fmt_lines[fl - 1][fc - probe_len : fc] == _PROBE_SPACES
    ]


def _iter_tracked_python_files() -> list[pathlib.Path]:
    """Return all git-tracked Python files under app/, ignoring inherited repo-location overrides."""
    env = {key: value for key, value in os.environ.items() if key not in _GIT_LOCATION_VARS}
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=APP_ROOT,
        env=env,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return [
        path
        for rel in out.split("\0")
        if rel.endswith(".py") and (path := APP_ROOT / rel).is_file()
    ]


class TestPython314ExceptConsistency:
    """Enforce consistent Python 3.14 PEP 758 except formatting via Ruff."""

    def test_detector_catches_fmt_suppressed_except_forms(self) -> None:
        """Guardrail detector catches inline, multiline, except*, and active fmt:off blocks."""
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

    @pytest.mark.parametrize(
        ("name", "snippet", "expected_lines"),
        [
            (
                "quoted_fmt_off_in_prose",
                "# Do not use '# fmt: off' here\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n",
                [],
            ),
            (
                "quoted_fmt_on_inside_off_block",
                "# fmt: off\n# Do not use '# fmt: on' here\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n# fmt: on\n",
                [5],
            ),
            (
                "quoted_fmt_skip_in_prose",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # do not write '# fmt: skip'\n    pass\n",
                [],
            ),
            (
                "fmt_skip_with_trailing_comment",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # fmt: skip  # reason\n    pass\n",
                [3],
            ),
            (
                "fmt_off_with_trailing_comment_ignored",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # fmt: off  # reason\n    pass\n",
                [],
            ),
            (
                "uppercase_fmt_skip_ignored",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # FMT: SKIP\n    pass\n",
                [],
            ),
            (
                "yapf_disable_block",
                "# yapf: disable\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n# yapf: enable\n",
                [4],
            ),
            (
                "fmt_off_ends_at_function_dedent",
                "def f():\n    # fmt: off\n    x = (1, 2)\n\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n",
                [],
            ),
            (
                "fmt_off_ends_before_next_function",
                "def f():\n    # fmt: off\n    x = (1, 2)\n\ndef g():\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                [],
            ),
            (
                "fmt_off_ends_at_inner_block_dedent",
                "def f():\n    if True:\n        # fmt: off\n        x = (1, 2)\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                [],
            ),
            (
                "module_level_fmt_off_between_functions",
                "def f():\n    x = 1\n\n# fmt: off\ndef g():\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                [8],
            ),
            (
                "nested_fmt_on_does_not_end_outer_fmt_off",
                "# fmt: off\nif True:\n    # fmt: on\n    x = 1\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n",
                [7],
            ),
            (
                "fmt_on_between_try_and_except_stays_suppressed",
                "# fmt: off\ntry:\n    a = 1\n# fmt: on\nexcept (ValueError, TypeError):\n    pass\n",
                [5],
            ),
            (
                "fmt_off_between_try_and_except_does_not_suppress",
                "try:\n    a = 1\n# fmt: off\nexcept (ValueError, TypeError):\n    pass\n",
                [],
            ),
            (
                "fmt_off_less_indented_before_try_suppresses",
                "def f():\n  # fmt: off\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                [5],
            ),
            (
                "inline_fmt_off_only_suppresses_first_handler",
                "try:\n    a = 1\nexcept (OSError, KeyError):  # fmt: off\n    pass\ntry:\n    b = 2\nexcept (ValueError, TypeError):\n    pass\n",
                [3],
            ),
            (
                "own_line_skip_inside_tuple_not_header_suppression",
                "try:\n    a = 1\nexcept (\n    # fmt: skip\n    ValueError,\n    TypeError,\n):\n    pass\n",
                [],
            ),
            (
                "after_lparen_skip_not_header_suppression",
                "try:\n    a = 1\nexcept (  # fmt: skip\n    ValueError,\n    TypeError,\n):\n    pass\n",
                [],
            ),
            (
                "unicode_line_separator_before_except",
                'S = "a\u2028b"  # fmt: skip\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n',
                [],
            ),
            (
                "unicode_line_separator_before_suppressed_except",
                'S = "a\u2028b"\ntry:\n    a = 1\nexcept (ValueError, TypeError):  # fmt: skip\n    pass\n',
                [4],
            ),
        ],
    )
    def test_detector_agrees_with_ruff_formatter(
        self, name: str, snippet: str, expected_lines: list[int]
    ) -> None:
        """Detector matches Ruff's py314 formatter behavior on pragma syntax and block scope."""
        assert _find_fmt_suppressed_except_lines(snippet) == expected_lines, (
            f"Case {name!r}: unexpected suppressed lines"
        )
        # For single-line parenthesized handlers, verify raw Ruff formatting independently
        # agrees on which handlers retain parentheses.
        if "except (\n" not in snippet and "except (  #" not in snippet:
            raw_formatted = subprocess.run(
                [sys.executable, "-m", "ruff", "format", "--stdin-filename", "core/probe.py"],
                input=snippet,
                cwd=APP_ROOT,
                capture_output=True,
                encoding="utf-8",
                check=True,
            ).stdout
            orig_headers = _find_except_header_colons(snippet)
            raw_headers = _find_except_header_colons(raw_formatted)
            raw_lines = io.StringIO(raw_formatted).readlines()
            ruff_kept_lines = [
                orig_start
                for (orig_start, _cl, _cc), (r_start, _rcl, _rcc) in zip(
                    orig_headers, raw_headers, strict=True
                )
                if "except (" in raw_lines[r_start - 1]
            ]
            assert ruff_kept_lines == expected_lines, (
                f"Case {name!r}: raw Ruff kept parens on {ruff_kept_lines}, expected {expected_lines}"
            )

    def test_no_fmt_skip_on_except_clauses(self) -> None:
        """Multi-exception ``except`` headers follow Ruff's py314 PEP 758 format without overrides."""
        tracked = _iter_tracked_python_files()
        # A scan of no files passes. Git exits 0 and lists nothing when this tree sits
        # untracked inside another repository, so the listing is held to a file it must name.
        assert pathlib.Path(__file__) in tracked, (
            f"`git ls-files` under {APP_ROOT} listed {len(tracked)} Python file(s) and not this "
            "test file: the scan would cover the wrong tree, or nothing."
        )
        violations = [
            f"  {py_file.relative_to(APP_ROOT)}:{lineno}"
            for py_file in tracked
            for lineno in _find_fmt_suppressed_except_lines(
                py_file.read_text(encoding="utf-8"),
                filename=py_file.relative_to(APP_ROOT).as_posix(),
            )
        ]
        assert not violations, (
            f"Found {len(violations)} `except` clause(s) suppressed from Ruff formatting.\n"
            "SKUEL targets Python 3.14 (PEP 758); let `ruff format` format multi-exception "
            "`except` clauses consistently without formatter overrides:\n" + "\n".join(violations)
        )
