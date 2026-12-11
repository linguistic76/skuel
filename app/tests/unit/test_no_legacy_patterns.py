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

# Ruff's formatting directives are case-sensitive:
# - Standalone own-line: `# fmt: off` / `# fmt: on` and `# yapf: disable` / `# yapf: enable`
# - Inline on a header line (standalone or `#`-delimited segment): `# fmt: skip` / `# fmt: off` / `# yapf: disable`
_FMT_PREFILTER_RE = re.compile(r"fmt:\s*(?:skip|off)|yapf:\s*disable")
_FMT_OFF_DIRECTIVE_RE = re.compile(r"^#\s*(?:fmt:\s*off|yapf:\s*disable)\s*$")
_FMT_ON_DIRECTIVE_RE = re.compile(r"^#\s*(?:fmt:\s*on|yapf:\s*enable)\s*$")
_INLINE_FMT_SEGMENT_RE = re.compile(r"^\s*(?:fmt:\s*(?:skip|off)|yapf:\s*disable)\s*$")
_NON_CODE_TOKENS = frozenset(
    {
        tokenize.NEWLINE,
        tokenize.NL,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
        tokenize.ENDMARKER,
        tokenize.ENCODING,
    }
)


def _is_inline_fmt_suppression(comment: str) -> bool:
    """Return True if a comment token contains an active Ruff inline suppression directive."""
    return any(_INLINE_FMT_SEGMENT_RE.fullmatch(segment) for segment in comment.split("#")[1:])


def _find_fmt_suppressed_except_lines(source: str) -> list[int]:
    """Return 1-based line numbers where an ``except`` header is suppressed from Ruff formatting.

    Matches Ruff's actual pragma syntax and block-scoping rules:
    - Prefilters on ``except`` and directive text before tokenizing.
    - Ignores string literals and prose comments quoting directives.
    - Scopes standalone ``# fmt: off`` / ``# yapf: disable`` to its enclosing indentation block.
    - Detects inline ``# fmt: skip`` / ``# fmt: off`` / ``# yapf: disable`` on single-line,
      multiline, and ``except*`` headers.
    """
    if "except" not in source or not _FMT_PREFILTER_RE.search(source):
        return []

    violations: list[int] = []
    fmt_off_col: int | None = None
    paren_depth = 0
    seen_code_on_line = False
    except_start_line: int | None = None
    except_colon_line: int | None = None
    except_flagged = False

    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        tok_type = tok.type
        tok_str = tok.string

        if tok_type in (tokenize.NEWLINE, tokenize.ENDMARKER):
            if except_colon_line is not None:
                if except_flagged and except_start_line is not None:
                    violations.append(except_start_line)
                except_start_line = None
                except_colon_line = None
                except_flagged = False
            seen_code_on_line = False
            continue

        if tok_type in (tokenize.NL, tokenize.ENCODING):
            seen_code_on_line = False
            continue

        if tok_type == tokenize.COMMENT:
            is_own_line = tok.line[: tok.start[1]].strip() == ""
            if except_start_line is not None:
                if _is_inline_fmt_suppression(tok_str):
                    except_flagged = True
            elif is_own_line and paren_depth == 0:
                if _FMT_OFF_DIRECTIVE_RE.fullmatch(tok_str):
                    if fmt_off_col is None or tok.start[1] < fmt_off_col:
                        fmt_off_col = tok.start[1]
                elif (
                    _FMT_ON_DIRECTIVE_RE.fullmatch(tok_str)
                    and fmt_off_col is not None
                    and tok.start[1] <= fmt_off_col
                ):
                    fmt_off_col = None
            continue

        if tok_type in _NON_CODE_TOKENS:
            continue

        if (
            not seen_code_on_line
            and paren_depth == 0
            and fmt_off_col is not None
            and tok.start[1] < fmt_off_col
        ):
            fmt_off_col = None
        seen_code_on_line = True

        if tok_type == tokenize.NAME and tok_str == "except" and except_start_line is None:
            except_start_line = tok.start[0]
            except_colon_line = None
            except_flagged = fmt_off_col is not None
            continue

        if tok_type == tokenize.OP:
            if tok_str in ("(", "[", "{"):
                paren_depth += 1
            elif tok_str in (")", "]", "}"):
                paren_depth = max(0, paren_depth - 1)
            elif (
                tok_str == ":"
                and paren_depth == 0
                and except_start_line is not None
                and except_colon_line is None
            ):
                except_colon_line = tok.start[0]

    return violations


def _iter_tracked_python_files() -> list[pathlib.Path]:
    """Return all git-tracked Python files under app/."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=APP_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [path for rel in out.split("\0") if rel and (path := APP_ROOT / rel).is_file()]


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
        ("name", "snippet", "expected_suppressed"),
        [
            (
                "quoted_fmt_off_in_prose",
                "# Do not use '# fmt: off' here\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n",
                False,
            ),
            (
                "quoted_fmt_on_inside_off_block",
                "# fmt: off\n# Do not use '# fmt: on' here\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n# fmt: on\n",
                True,
            ),
            (
                "quoted_fmt_skip_in_prose",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # do not write '# fmt: skip'\n    pass\n",
                False,
            ),
            (
                "fmt_skip_with_trailing_comment",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # fmt: skip  # reason\n    pass\n",
                True,
            ),
            (
                "uppercase_fmt_skip_ignored",
                "try:\n    a = 1\nexcept (ValueError, TypeError):  # FMT: SKIP\n    pass\n",
                False,
            ),
            (
                "yapf_disable_block",
                "# yapf: disable\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n# yapf: enable\n",
                True,
            ),
            (
                "fmt_off_ends_at_function_dedent",
                "def f():\n    # fmt: off\n    x = (1, 2)\n\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n",
                False,
            ),
            (
                "fmt_off_ends_before_next_function",
                "def f():\n    # fmt: off\n    x = (1, 2)\n\ndef g():\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                False,
            ),
            (
                "fmt_off_ends_at_inner_block_dedent",
                "def f():\n    if True:\n        # fmt: off\n        x = (1, 2)\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                False,
            ),
            (
                "module_level_fmt_off_between_functions",
                "def f():\n    x = 1\n\n# fmt: off\ndef g():\n    try:\n        a = 1\n    except (ValueError, TypeError):\n        pass\n",
                True,
            ),
            (
                "nested_fmt_on_does_not_end_outer_fmt_off",
                "# fmt: off\nif True:\n    # fmt: on\n    x = 1\ntry:\n    a = 1\nexcept (ValueError, TypeError):\n    pass\n",
                True,
            ),
            (
                "inline_fmt_off_on_except_does_not_leak",
                "try:\n    a = 1\nexcept (OSError, KeyError):  # fmt: off\n    pass\ntry:\n    b = 2\nexcept (ValueError, TypeError):\n    pass\n",
                False,
            ),
        ],
    )
    def test_detector_agrees_with_ruff_formatter(
        self, name: str, snippet: str, expected_suppressed: bool
    ) -> None:
        """Detector matches Ruff's py314 formatter behavior on pragma syntax and block scope."""
        formatted = subprocess.run(
            [sys.executable, "-m", "ruff", "format", "--stdin-filename", "core/probe.py"],
            input=snippet,
            cwd=APP_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        ruff_kept_parens = "except (ValueError, TypeError):" in formatted
        assert ruff_kept_parens is expected_suppressed, (
            f"Case {name!r}: expected Ruff suppression={expected_suppressed}, got {ruff_kept_parens}"
        )
        target_line = next(
            idx
            for idx, line in enumerate(snippet.splitlines(), start=1)
            if "except (ValueError, TypeError):" in line
        )
        detected = _find_fmt_suppressed_except_lines(snippet)
        assert (target_line in detected) is ruff_kept_parens, (
            f"Case {name!r}: detector ({detected}) disagreed with Ruff formatter on line {target_line}"
        )

    def test_no_fmt_skip_on_except_clauses(self) -> None:
        """Multi-exception ``except`` headers follow Ruff's py314 PEP 758 format without overrides."""
        violations = [
            f"  {py_file.relative_to(APP_ROOT)}:{lineno}"
            for py_file in _iter_tracked_python_files()
            for lineno in _find_fmt_suppressed_except_lines(py_file.read_text(encoding="utf-8"))
        ]
        assert not violations, (
            f"Found {len(violations)} `except` clause(s) suppressed from Ruff formatting.\n"
            "SKUEL targets Python 3.14 (PEP 758); let `ruff format` format multi-exception "
            "`except` clauses consistently without formatter overrides:\n" + "\n".join(violations)
        )
