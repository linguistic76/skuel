#!/usr/bin/env python3
"""
Skills Metadata Validator

Validates the skills metadata registry and skill directory structure:
1. All skills in metadata exist as directories
2. SKILL.md present; oversized monolithic SKILL.md nudged to split (progressive disclosure)
3. No circular dependencies in dependency graph
4. All primary_docs exist
5. Documentation has backlinks (related_skills field)
6. Registry completeness — every skill directory is registered in metadata
7. related_skills references resolve to real skills
8. Every ADR a SKILL.md cites is listed in that skill's related_adrs (the closure;
   curated extras allowed, reference files free to mention)
9. Every SKILL.md declares valid YAML frontmatter with matching name and non-empty description

Usage:
    uv run python scripts/skills_validator.py           # Full validation
    uv run python scripts/skills_validator.py --json    # JSON output
"""

import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from core.utils.frontmatter import parse_frontmatter as _parse_frontmatter

# An ADR citation anywhere in prose or code — bare (ADR-020) or the full filename
# (ADR-030-dual-track-assessment-pattern.md). The number pattern also matches inside
# a filename; the closure check separates the two by span.
_ADR_CITATION = re.compile(r"\bADR-(\d{3})\b")
_ADR_FILENAME = re.compile(r"\bADR-\d{3}-[\w.-]+?\.md\b")

# Soft line limit for SKILL.md before we nudge toward progressive disclosure.
# Claude Code's guidance: keep SKILL.md under ~500 lines and move detail into
# supporting files that load on demand (the whole body re-enters context on use).
SKILL_MD_SOFT_LINE_LIMIT = 500


@dataclass
class ValidationError:
    """A validation error found during checks."""

    check: str
    severity: str  # error | warning
    message: str
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class ValidationReport:
    """Complete validation report."""

    total_skills: int
    passed_checks: int
    failed_checks: int
    warnings: int
    total_checks: int = 0
    errors: list[ValidationError] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return len([e for e in self.errors if e.severity == "error"]) > 0

    @property
    def has_warnings(self) -> bool:
        return len([e for e in self.errors if e.severity == "warning"]) > 0


def load_skills_metadata(metadata_path: Path) -> dict:
    """Load and parse the skills metadata YAML file."""
    if not metadata_path.exists():
        print(f"Error: Skills metadata not found at {metadata_path}", file=sys.stderr)
        sys.exit(1)

    try:
        content = metadata_path.read_text(encoding="utf-8")
        return yaml.safe_load(content)
    except yaml.YAMLError as e:
        print(f"Error: Failed to parse skills metadata: {e}", file=sys.stderr)
        sys.exit(1)


def validate_skill_directories(skills: list[dict], skills_dir: Path) -> list[ValidationError]:
    """Check that all skills in metadata exist as directories."""
    errors = []

    for skill in skills:
        skill_name = skill.get("name")
        if not skill_name:
            errors.append(
                ValidationError(
                    check="skill_directories",
                    severity="error",
                    message="Skill missing 'name' field in metadata",
                    context={"skill": skill},
                )
            )
            continue

        skill_dir = skills_dir / skill_name
        if not skill_dir.exists():
            errors.append(
                ValidationError(
                    check="skill_directories",
                    severity="error",
                    message=f"Skill directory not found: {skill_name}",
                    context={"skill": skill_name, "expected_path": str(skill_dir)},
                )
            )
        elif not skill_dir.is_dir():
            errors.append(
                ValidationError(
                    check="skill_directories",
                    severity="error",
                    message=f"Skill path is not a directory: {skill_name}",
                    context={"skill": skill_name, "path": str(skill_dir)},
                )
            )

    return errors


def validate_required_files(skills: list[dict], skills_dir: Path) -> list[ValidationError]:
    """Check SKILL.md exists, and nudge oversized monolithic skills to split.

    Per Claude Code's own guidance, ``SKILL.md`` is the only required file (it is
    the entry point the Skill tool loads), supporting-file *names are arbitrary*,
    and SKILL.md should stay under ~500 lines because the whole body re-enters
    context on every invocation. So:

    - **Error:** SKILL.md missing.
    - **Warning (progressive disclosure):** SKILL.md exceeds the soft line limit
      AND the skill has no supporting reference files (any ``*.md`` besides
      SKILL.md). We nudge by *size + monolithic shape*, not by the absence of
      specifically-named QUICK_REFERENCE.md / PATTERNS.md files -- a small
      single-file skill is perfectly valid, and a skill that already splits detail
      into ALERTING.md / reference.md / etc. is well-organized regardless of name.
    """
    errors = []

    for skill in skills:
        skill_name = skill.get("name")
        if not skill_name:
            continue

        skill_dir = skills_dir / skill_name
        if not skill_dir.exists():
            # Already reported in validate_skill_directories
            continue

        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            errors.append(
                ValidationError(
                    check="required_files",
                    severity="error",
                    message=f"Missing required file: {skill_name}/SKILL.md",
                    context={
                        "skill": skill_name,
                        "missing_file": "SKILL.md",
                        "expected_path": str(skill_md),
                    },
                )
            )
            continue

        line_count = len(skill_md.read_text(encoding="utf-8").splitlines())
        support_files = [p.name for p in skill_dir.glob("*.md") if p.name != "SKILL.md"]
        if line_count > SKILL_MD_SOFT_LINE_LIMIT and not support_files:
            errors.append(
                ValidationError(
                    check="required_files",
                    severity="warning",
                    message=(
                        f"{skill_name}/SKILL.md is {line_count} lines with no supporting "
                        f"files -- consider progressive disclosure (soft limit "
                        f"{SKILL_MD_SOFT_LINE_LIMIT})"
                    ),
                    context={
                        "skill": skill_name,
                        "lines": line_count,
                        "limit": SKILL_MD_SOFT_LINE_LIMIT,
                        "suggestion": (
                            "Move detailed reference material into separate .md files "
                            "(any name) and link them from SKILL.md so they load on demand"
                        ),
                    },
                )
            )

    return errors


def validate_registry_completeness(skills: list[dict], skills_dir: Path) -> list[ValidationError]:
    """Check every skill directory is registered in metadata (catches drift).

    The forward checks only walk metadata -> directory, so a skill added on disk
    but never registered is invisible (no required-file, backlink, or dependency
    validation). This walks directory -> metadata. Directories prefixed with ``_``
    (e.g. ``_templates`` scaffolding) are not skills and are skipped.
    """
    registered = {s.get("name") for s in skills if s.get("name")}
    errors = []

    for entry in sorted(skills_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith("_"):
            continue
        if entry.name not in registered:
            errors.append(
                ValidationError(
                    check="registry_completeness",
                    severity="error",
                    message=f"Skill directory not registered in metadata: {entry.name}",
                    context={
                        "skill": entry.name,
                        "suggestion": f"Add a '{entry.name}' entry to skills_metadata.yaml",
                    },
                )
            )

    return errors


def validate_related_skills_references(
    skills_dir: Path, project_root: Path
) -> list[ValidationError]:
    """Check every doc's ``related_skills`` names a real skill (catches stale renames).

    The backlink check only verifies the skill -> doc direction. This verifies the
    doc -> skill direction across all docs, surfacing retired/renamed skill names
    (e.g. ``js-alpine`` -> ``ui-browser``) left behind in frontmatter.
    """
    real = {p.name for p in skills_dir.iterdir() if p.is_dir() and not p.name.startswith("_")}
    errors = []

    for doc in sorted((project_root / "docs").rglob("*.md")):
        frontmatter = parse_frontmatter(doc)
        for skill_name in frontmatter.get("related_skills", []) or []:
            if skill_name not in real:
                rel = doc.relative_to(project_root)
                errors.append(
                    ValidationError(
                        check="related_skills_references",
                        severity="warning",
                        message=f"Doc references unknown skill '{skill_name}': /{rel}",
                        context={
                            "skill": skill_name,
                            "doc": f"/{rel}",
                            "suggestion": (
                                f"'{skill_name}' is not a current skill -- update it to a "
                                "real skill or remove it"
                            ),
                        },
                    )
                )

    return errors


def validate_skill_md_adr_closure(skills: list[dict], skills_dir: Path) -> list[ValidationError]:
    """Every ADR a skill's ``SKILL.md`` cites is listed in its ``related_adrs``.

    ``SKILL.md`` is the file that defines the skill — the whole of it re-enters context
    on use — so an ADR it cites is one the skill's guidance depends on, and the registry
    (hence the cross-reference index, hence the ADR's own ``related_skills`` backlink)
    must say so. The supporting files (``reference.md``, ``PATTERNS.md``, …) may mention
    an ADR freely. ``related_adrs`` may hold MORE than this closure — curated extras —
    never less.

    A citation that carries the full filename must be listed by that filename (or by a
    bare number, which the cross-reference resolver only accepts when the number is
    unique): three ADRs share the number 030, and a registry entry for one of them says
    nothing about a citation of another. A bare citation in prose cannot pick a file, so
    it is satisfied by any entry with its number — there the choice is the author's.
    """
    errors: list[ValidationError] = []
    for skill in skills:
        name = str(skill.get("name", ""))
        skill_md = skills_dir / name / "SKILL.md"
        if not name or not skill_md.exists():
            continue  # Check 2 reports the missing file
        listed_files: set[str] = set()  # full-filename entries
        listed_bare: set[str] = set()  # bare-number entries
        for entry in skill.get("related_adrs", []) or []:
            entry = str(entry)
            if _ADR_FILENAME.fullmatch(entry):
                listed_files.add(entry)
            elif _ADR_CITATION.fullmatch(entry):
                listed_bare.add(entry)
        # Any entry, either form, names its number; a bare citation is satisfied by that.
        listed_numbers = listed_bare | {f[:7] for f in listed_files}

        text = skill_md.read_text()
        file_spans = [m.span() for m in _ADR_FILENAME.finditer(text)]
        cited_files = sorted({m.group(0) for m in _ADR_FILENAME.finditer(text)})
        cited_bare = sorted(
            {
                m.group(0)
                for m in _ADR_CITATION.finditer(text)
                if not any(s <= m.start() < e for s, e in file_spans)
            }
        )
        # A filename citation is satisfied by that filename, or by a BARE entry of its
        # number — never by a different file of the same number ("ADR-030-…" → "ADR-030").
        missing = [f for f in cited_files if f not in listed_files and f[:7] not in listed_bare]
        missing += [n for n in cited_bare if n not in listed_numbers]
        errors.extend(
            ValidationError(
                check="skill_md_adr_closure",
                severity="error",
                message=f"@{name}: SKILL.md cites {adr} but related_adrs does not list it",
                context={
                    "skill": name,
                    "adr": adr,
                    "suggestion": (
                        f"Add {adr} to @{name}'s related_adrs in skills_metadata.yaml "
                        "(the full filename if the number is shared by several ADRs) "
                        "and declare the skill in that ADR's related_skills — or move "
                        "the mention out of SKILL.md into a reference file"
                    ),
                },
            )
            for adr in missing
        )
    return errors


def validate_skill_frontmatter(skills: list[dict], skills_dir: Path) -> list[ValidationError]:
    """Check every SKILL.md has valid YAML frontmatter with matching name and description.

    Both Antigravity and Claude Code rely on ``name`` and ``description`` in YAML
    frontmatter for progressive-disclosure skill discovery. Missing frontmatter,
    unquoted colons that break YAML parsing, or a mismatched ``name`` silently
    prevent a skill from registering.
    """
    errors: list[ValidationError] = []

    for skill in skills:
        skill_name = skill.get("name")
        if not skill_name:
            continue

        skill_md = skills_dir / skill_name / "SKILL.md"
        if not skill_md.exists():
            continue

        parsed = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
        if parsed.is_error:
            errors.append(
                ValidationError(
                    check="skill_frontmatter",
                    severity="error",
                    message=(
                        f"Invalid YAML frontmatter in {skill_name}/SKILL.md: "
                        f"{parsed.expect_error().display_message}"
                    ),
                    context={"skill": skill_name, "path": str(skill_md)},
                )
            )
            continue

        frontmatter = parsed.value[0]
        declared_name = frontmatter.get("name")
        if declared_name != skill_name:
            errors.append(
                ValidationError(
                    check="skill_frontmatter",
                    severity="error",
                    message=(
                        f"{skill_name}/SKILL.md frontmatter 'name' must equal "
                        f"'{skill_name}' (got {declared_name!r})"
                    ),
                    context={"skill": skill_name, "declared_name": declared_name},
                )
            )

        description = frontmatter.get("description")
        if not isinstance(description, str) or not description.strip():
            errors.append(
                ValidationError(
                    check="skill_frontmatter",
                    severity="error",
                    message=f"{skill_name}/SKILL.md frontmatter missing non-empty 'description'",
                    context={"skill": skill_name},
                )
            )

    return errors


def build_dependency_graph(skills: list[dict]) -> dict[str, list[str]]:
    """Build dependency graph from skills metadata."""
    graph: dict[str, list[str]] = {}

    for skill in skills:
        skill_name = skill.get("name")
        if not skill_name:
            continue

        dependencies = skill.get("dependencies", [])
        graph[skill_name] = dependencies

    return graph


def detect_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """
    Detect cycles in dependency graph using DFS.

    Returns list of cycles (each cycle is a list of skill names).
    """
    cycles = []
    visited = set()
    rec_stack = set()

    def dfs(node: str, path: list[str]) -> None:
        visited.add(node)
        rec_stack.add(node)
        path.append(node)

        for neighbor in graph.get(node, []):
            if neighbor not in visited:
                dfs(neighbor, path.copy())
            elif neighbor in rec_stack:
                # Cycle detected
                cycle_start = path.index(neighbor)
                cycle = [*path[cycle_start:], neighbor]
                cycles.append(cycle)

        rec_stack.remove(node)

    for node in graph:
        if node not in visited:
            dfs(node, [])

    return cycles


def validate_no_cycles(skills: list[dict]) -> list[ValidationError]:
    """Check that dependency graph has no circular dependencies."""
    errors = []
    graph = build_dependency_graph(skills)
    cycles = detect_cycles(graph)

    for cycle in cycles:
        cycle_str = " → ".join(cycle)
        errors.append(
            ValidationError(
                check="no_cycles",
                severity="error",
                message=f"Circular dependency detected: {cycle_str}",
                context={"cycle": cycle},
            )
        )

    return errors


def validate_primary_docs(skills: list[dict], project_root: Path) -> list[ValidationError]:
    """Check that all primary_docs referenced in metadata exist."""
    errors = []

    for skill in skills:
        skill_name = skill.get("name")
        if not skill_name:
            continue

        primary_docs = skill.get("primary_docs", [])
        for doc_path_str in primary_docs:
            # Convert to absolute path
            if doc_path_str.startswith("/"):
                doc_path = project_root / doc_path_str.lstrip("/")
            else:
                doc_path = project_root / doc_path_str

            if not doc_path.exists():
                errors.append(
                    ValidationError(
                        check="primary_docs",
                        severity="error",
                        message=f"Primary doc not found for skill '{skill_name}': {doc_path_str}",
                        context={
                            "skill": skill_name,
                            "doc": doc_path_str,
                            "resolved_path": str(doc_path),
                        },
                    )
                )

    return errors


def parse_frontmatter(doc_path: Path) -> dict:
    """
    Parse YAML frontmatter from a markdown file.

    Returns empty dict if no frontmatter found.
    """
    content = doc_path.read_text(encoding="utf-8")
    parsed = _parse_frontmatter(content)
    if parsed.is_error:
        print(f"⚠️  {doc_path}: {parsed.expect_error().display_message}", file=sys.stderr)
        return {}
    return parsed.value[0]


def validate_backlinks(skills: list[dict], project_root: Path) -> list[ValidationError]:
    """
    Check that docs referenced in primary_docs have backlinks to skills.

    Docs should have 'related_skills' field in frontmatter.
    """
    errors = []

    for skill in skills:
        skill_name = skill.get("name")
        if not skill_name:
            continue

        primary_docs = skill.get("primary_docs", [])
        for doc_path_str in primary_docs:
            # Convert to absolute path
            if doc_path_str.startswith("/"):
                doc_path = project_root / doc_path_str.lstrip("/")
            else:
                doc_path = project_root / doc_path_str

            if not doc_path.exists():
                # Already reported in validate_primary_docs
                continue

            # Parse frontmatter
            frontmatter = parse_frontmatter(doc_path)
            related_skills = frontmatter.get("related_skills", [])

            if not related_skills:
                errors.append(
                    ValidationError(
                        check="backlinks",
                        severity="warning",
                        message=f"Doc missing 'related_skills' field: {doc_path_str}",
                        context={
                            "skill": skill_name,
                            "doc": doc_path_str,
                            "suggestion": f"Add 'related_skills: [{skill_name}]' to frontmatter",
                        },
                    )
                )
            elif skill_name not in related_skills:
                errors.append(
                    ValidationError(
                        check="backlinks",
                        severity="warning",
                        message=f"Doc missing backlink to skill '{skill_name}': {doc_path_str}",
                        context={
                            "skill": skill_name,
                            "doc": doc_path_str,
                            "current_skills": related_skills,
                            "suggestion": f"Add '{skill_name}' to related_skills list",
                        },
                    )
                )

    return errors


def _progress(message: str = "") -> None:
    """Progress narration goes to stderr — stdout is the report channel.

    CI's Generate Metrics job runs `--json > skills.json` and json.load()s the
    result; any narration on stdout corrupts it (broke every main push until
    2026-08-07).
    """
    print(message, file=sys.stderr)


def run_validation(project_root: Path) -> ValidationReport:
    """Run all validation checks and generate report."""
    skills_dir = project_root / ".claude" / "skills"
    metadata_path = skills_dir / "skills_metadata.yaml"

    # Load metadata
    metadata = load_skills_metadata(metadata_path)
    skills = metadata.get("skills", [])

    if not skills:
        print("Error: No skills found in metadata", file=sys.stderr)
        sys.exit(1)

    # Run all validation checks
    all_errors: list[ValidationError] = []

    _progress("Running validation checks...")
    _progress()

    # Check 1: Skill directories exist
    _progress("1. Checking skill directories...")
    errors = validate_skill_directories(skills, skills_dir)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ❌ Found {len(errors)} error(s)")
    else:
        _progress("   ✅ All skill directories exist")

    # Check 2: Required files present (SKILL.md hard; size-aware split nudge)
    _progress("2. Checking required files...")
    errors = validate_required_files(skills, skills_dir)
    all_errors.extend(errors)
    file_errors = [e for e in errors if e.severity == "error"]
    file_warnings = [e for e in errors if e.severity == "warning"]
    if file_errors:
        _progress(f"   ❌ Found {len(file_errors)} error(s)")
    elif file_warnings:
        _progress(f"   ⚠️  {len(file_warnings)} oversized SKILL.md(s) (consider splitting)")
    else:
        _progress("   ✅ All SKILL.md files present and right-sized")

    # Check 3: No circular dependencies
    _progress("3. Checking for circular dependencies...")
    errors = validate_no_cycles(skills)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ❌ Found {len(errors)} cycle(s)")
    else:
        _progress("   ✅ No circular dependencies")

    # Check 4: Primary docs exist
    _progress("4. Checking primary documentation...")
    errors = validate_primary_docs(skills, project_root)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ❌ Found {len(errors)} error(s)")
    else:
        _progress("   ✅ All primary docs exist")

    # Check 5: Documentation backlinks
    _progress("5. Checking documentation backlinks...")
    errors = validate_backlinks(skills, project_root)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ⚠️  Found {len(errors)} warning(s)")
    else:
        _progress("   ✅ All backlinks present")

    # Check 6: Registry completeness (every skill dir is registered)
    _progress("6. Checking registry completeness...")
    errors = validate_registry_completeness(skills, skills_dir)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ❌ Found {len(errors)} unregistered skill director(ies)")
    else:
        _progress("   ✅ Every skill directory is registered")

    # Check 7: related_skills references resolve to real skills
    _progress("7. Checking related_skills references...")
    errors = validate_related_skills_references(skills_dir, project_root)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ⚠️  Found {len(errors)} stale reference(s)")
    else:
        _progress("   ✅ All related_skills references resolve")

    # Check 8: every ADR a SKILL.md cites is in that skill's related_adrs
    _progress("8. Checking SKILL.md ADR citations against related_adrs...")
    errors = validate_skill_md_adr_closure(skills, skills_dir)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ❌ Found {len(errors)} cited-but-unlisted ADR(s)")
    else:
        _progress("   ✅ Every ADR cited in a SKILL.md is listed in its related_adrs")

    # Check 9: every SKILL.md declares valid YAML frontmatter (name + description)
    _progress("9. Checking SKILL.md YAML frontmatter...")
    errors = validate_skill_frontmatter(skills, skills_dir)
    all_errors.extend(errors)
    if errors:
        _progress(f"   ❌ Found {len(errors)} frontmatter error(s)")
    else:
        _progress("   ✅ Every SKILL.md has valid frontmatter with name and description")

    _progress()

    total_checks = 9

    # Generate report
    error_count = len([e for e in all_errors if e.severity == "error"])
    warning_count = len([e for e in all_errors if e.severity == "warning"])
    passed_count = total_checks - (1 if error_count > 0 else 0) - (1 if warning_count > 0 else 0)

    return ValidationReport(
        total_skills=len(skills),
        passed_checks=passed_count,
        failed_checks=len(all_errors),
        warnings=warning_count,
        total_checks=total_checks,
        errors=all_errors,
    )


def print_detailed_errors(report: ValidationReport) -> None:
    """Print detailed error messages."""
    if not report.errors:
        return

    print("Detailed Validation Results:")
    print("=" * 60)
    print()

    # Group by check type
    by_check: dict[str, list[ValidationError]] = {}
    for error in report.errors:
        if error.check not in by_check:
            by_check[error.check] = []
        by_check[error.check].append(error)

    for check, errors in by_check.items():
        print(f"{check.upper().replace('_', ' ')}:")
        for error in errors:
            severity_marker = "❌" if error.severity == "error" else "⚠️"
            print(f"  {severity_marker} {error.message}")

            # Print context if helpful
            if error.check == "backlinks" and "suggestion" in error.context:
                print(f"      💡 {error.context['suggestion']}")

        print()


def print_summary(report: ValidationReport) -> None:
    """Print validation summary."""
    print("=" * 60)
    print("VALIDATION SUMMARY")
    print("=" * 60)
    print(f"Total skills: {report.total_skills}")
    print(f"Checks passed: {report.passed_checks}/{report.total_checks}")
    print(f"Errors: {len([e for e in report.errors if e.severity == 'error'])}")
    print(f"Warnings: {report.warnings}")
    print()

    if not report.has_errors and not report.has_warnings:
        print("✅ All validation checks passed!")
    elif not report.has_errors:
        print("⚠️  Validation passed with warnings")
    else:
        print("❌ Validation failed - please fix errors above")

    print("=" * 60)


def main() -> None:
    args = sys.argv[1:]

    # Find project root
    script_dir = Path(__file__).parent
    project_root = script_dir.parent

    # Run validation
    report = run_validation(project_root)

    # Output based on flags
    if "--json" in args:
        import json

        output = asdict(report)
        print(json.dumps(output, indent=2, default=str))
    else:
        if report.errors:
            print_detailed_errors(report)
        print_summary(report)

    # Exit with error code if validation failed
    if report.has_errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
