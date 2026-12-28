#!/usr/bin/env python3
"""Post-commit documentation and skill staleness analyzer.

Collects changed code files from a git commit, finds documentation and skill
files referencing those filenames, and cross-references ``skills_metadata.yaml``
to surface potentially stale docs and skills.

Serves three callers from one implementation:
1. Direct CLI (``./dev docs-check [REV]``) — prints human-readable guidance for
   any commit, as often as it is asked.
2. Claude Code's ``PostToolUse`` hook (``.claude/hooks/post-commit-docs.sh``) —
   ``--hook claude``.
3. Antigravity's ``PostToolUse`` and ``PreInvocation`` hooks
   (``../.agents/hooks.json``) — ``--hook antigravity``.

A hook reads the assistant's record of the call on stdin. When the command mentions a
commit, whether one was made and which is git's answer (``newest_commit_made_here``),
and each is reported once.

See: /docs/tools/AUTOMATIC_DOCS_CHECK.md
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

APP_ROOT = Path(__file__).resolve().parent.parent

CODE_SUFFIXES = frozenset({".py", ".js", ".css", ".sh", ".toml", ".yaml", ".yml"})
MAX_BASENAME_PATTERNS = 20
MAX_LISTED_ITEMS = 15

COMMIT_WINDOW = "30 minutes ago"

# Kept in the worktree's own git directory, where both assistants read them.
LAST_CHECKED = "skuel-docs-check-last"
PENDING_ADVISORY = "skuel-docs-check-pending"


@dataclass(frozen=True)
class CommitDocsReport:
    """Analysis result for a single git commit."""

    sha: str
    diff_stat: str
    changed_files: tuple[str, ...]
    new_docs: tuple[str, ...]
    referencing_docs: tuple[str, ...]
    flagged_skills: tuple[str, ...]

    @property
    def has_findings(self) -> bool:
        return bool(self.referencing_docs or self.new_docs)


def _run_git(repo_root: Path, *args: str) -> str | None:
    """Run a read-only git command and return stripped stdout, or None on failure."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError:
        return None
    except subprocess.SubprocessError:
        return None
    return completed.stdout.strip()


def newest_commit_made_here(app_root: Path) -> str | None:
    """Return the newest commit ``git commit`` made in this worktree in the last half hour.

    HEAD's reflog is the record: git writes a ``commit`` entry there for each one, however
    the command was written and whatever ran after it. A checkout, a merge or a pull writes
    another kind of entry, and a commit made in another worktree or repository writes none.
    """
    sha = _run_git(
        app_root,
        "rev-list",
        "--walk-reflogs",
        "--max-count=1",
        f"--since={COMMIT_WINDOW}",
        "--grep-reflog=^commit",
        "HEAD",
    )
    return sha or None


def _doc_scan_targets(app_root: Path) -> list[Path]:
    """Markdown files inspected for references to changed filenames."""
    targets = [
        root_file
        for root_file in (app_root / "CLAUDE.md", app_root / "GEMINI.md")
        if root_file.is_file()
    ]
    for folder in (app_root / "docs", app_root / ".claude" / "skills"):
        if folder.is_dir():
            targets.extend(sorted(folder.rglob("*.md")))
    return targets


def find_referencing_docs(app_root: Path, changed_files: list[str]) -> list[str]:
    """Return sorted app-relative doc paths mentioning any changed code filename."""
    basenames: list[str] = []
    seen: set[str] = set()
    for rel in changed_files:
        name = Path(rel).name
        if not name or name in seen:
            continue
        seen.add(name)
        basenames.append(name)
        if len(basenames) >= MAX_BASENAME_PATTERNS:
            break

    if not basenames:
        return []

    pattern = re.compile("|".join(re.escape(name) for name in basenames))
    hits: list[str] = []
    for doc_path in _doc_scan_targets(app_root):
        try:
            text = doc_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if pattern.search(text):
            hits.append(doc_path.relative_to(app_root).as_posix())
    return sorted(set(hits))


def find_flagged_skills(app_root: Path, referencing_docs: list[str]) -> list[str]:
    """Cross-reference ``skills_metadata.yaml`` to list affected skills."""
    if not referencing_docs or yaml is None:
        return []

    metadata_path = app_root / ".claude" / "skills" / "skills_metadata.yaml"
    if not metadata_path.is_file():
        return []

    try:
        raw = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
    except OSError:
        return []
    except yaml.YAMLError:
        return []

    if not isinstance(raw, dict):
        return []

    ref_set = set(referencing_docs)
    flagged: list[str] = []
    for skill in raw.get("skills", []) or []:
        if not isinstance(skill, dict):
            continue
        name = skill.get("name")
        if not isinstance(name, str) or not name:
            continue

        reasons: list[str] = []
        for doc in skill.get("primary_docs", []) or []:
            if not isinstance(doc, str):
                continue
            doc_rel = doc.lstrip("/")
            if doc_rel in ref_set:
                doc_name = doc_rel.rsplit("/", 1)[-1]
                reasons.append(f"primary doc {doc_name} references changed files")
                break

        skill_prefix = f".claude/skills/{name}/"
        if any(ref.startswith(skill_prefix) for ref in referencing_docs):
            reasons.append("skill file directly references changed files")

        if reasons:
            flagged.append(f"  - @{name} ({reasons[0]})")

    return flagged


def analyze_commit(app_root: Path, rev: str = "HEAD") -> CommitDocsReport | None:
    """Analyze ``rev`` and return a report, or None if git/commit inspection fails."""
    if not rev or not rev.strip():
        return None

    repo_root = app_root.parent
    sha = _run_git(repo_root, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}")
    if not sha:
        return None

    changed_raw = _run_git(
        repo_root,
        "diff-tree",
        "--diff-merges=first-parent",
        "--root",
        "--no-commit-id",
        "--name-only",
        "-r",
        sha,
    )
    if changed_raw is None:
        return None

    changed_lines = [line for line in changed_raw.splitlines() if line.strip()]
    changed_code = [p for p in changed_lines if Path(p).suffix.lower() in CODE_SUFFIXES]
    if not changed_code:
        return CommitDocsReport(
            sha=sha,
            diff_stat="",
            changed_files=(),
            new_docs=(),
            referencing_docs=(),
            flagged_skills=(),
        )

    stat_raw = _run_git(
        repo_root,
        "diff-tree",
        "--diff-merges=first-parent",
        "--root",
        "--no-commit-id",
        "--stat",
        sha,
    )
    if stat_raw is None:
        return None
    stat_lines = [line.strip() for line in stat_raw.splitlines() if line.strip()]
    diff_stat = stat_lines[-1] if stat_lines else ""

    added_raw = _run_git(
        repo_root,
        "diff-tree",
        "--diff-merges=first-parent",
        "--root",
        "--no-commit-id",
        "--diff-filter=A",
        "--name-only",
        "-r",
        sha,
    )
    if added_raw is None:
        return None
    new_docs = [p for p in added_raw.splitlines() if p.endswith(".md")]

    referencing_docs = find_referencing_docs(app_root, changed_code)
    flagged_skills = find_flagged_skills(app_root, referencing_docs)

    return CommitDocsReport(
        sha=sha,
        diff_stat=diff_stat,
        changed_files=tuple(changed_code),
        new_docs=tuple(new_docs),
        referencing_docs=tuple(referencing_docs),
        flagged_skills=tuple(flagged_skills),
    )


def _format_bullets(items: tuple[str, ...]) -> str:
    shown = [f"  - {item}" for item in items[:MAX_LISTED_ITEMS]]
    overflow = len(items) - MAX_LISTED_ITEMS
    if overflow > 0:
        shown.append(f"  - ... and {overflow} more")
    return "\n".join(shown)


def format_advisory(report: CommitDocsReport) -> str:
    """Format the full review advisory for an assistant or developer."""
    sections = [
        "POST-COMMIT DOCS CHECK: A commit just landed. Review whether any documentation needs updating.",
        f"Commit: {report.sha[:12]} ({report.diff_stat})"
        if report.diff_stat
        else f"Commit: {report.sha[:12]}",
        f"Changed code files ({len(report.changed_files)}):\n{_format_bullets(report.changed_files)}",
    ]

    if report.referencing_docs:
        sections.append(
            f"Docs that reference changed files ({len(report.referencing_docs)}):\n"
            f"{_format_bullets(report.referencing_docs)}"
        )

    if report.new_docs:
        sections.append(
            f"Newly added .md files (may need INDEX.md entry):\n{_format_bullets(report.new_docs)}"
        )

    if report.flagged_skills:
        skills_body = "\n".join(report.flagged_skills)
        sections.append(
            f"Skills that may need review ({len(report.flagged_skills)}):\n{skills_body}"
        )

    sections.append(
        "ACTION: Using your understanding of what this commit changed and why, determine if any "
        "of the flagged docs are actually stale. For each stale doc, apply targeted updates. "
        "Also check flagged skills for stale content. If nothing is stale, confirm no updates "
        "needed. Do NOT update docs for trivial changes (typo fixes, formatting, import reordering)."
    )
    return "\n\n".join(sections)


def format_summary(report: CommitDocsReport) -> str:
    """Format a one-line summary for user-facing hook banners."""
    parts = [f"Post-commit docs check: {len(report.changed_files)} files changed"]
    if report.referencing_docs:
        parts.append(f"{len(report.referencing_docs)} docs may need review")
    if report.flagged_skills:
        parts.append(f"{len(report.flagged_skills)} skills flagged")
    return ", ".join(parts)


def _state_file(app_root: Path, name: str) -> Path | None:
    """Return where this worktree's git directory keeps ``name``, or None outside a repository."""
    path = _run_git(app_root, "rev-parse", "--path-format=absolute", "--git-path", name)
    return Path(path) if path else None


def report_new_commit(app_root: Path, command: str) -> CommitDocsReport | None:
    """Report on the newest commit made here, the first time a command mentions a commit.

    None when there is nothing to tell: no commit, one already checked, or one that flags
    nothing.
    """
    if "commit" not in command:
        return None
    sha = newest_commit_made_here(app_root)
    checked = _state_file(app_root, LAST_CHECKED)
    if sha is None or checked is None:
        return None
    if checked.is_file() and checked.read_text(encoding="utf-8").strip() == sha:
        return None
    checked.write_text(f"{sha}\n", encoding="utf-8")
    report = analyze_commit(app_root, rev=sha)
    return report if report is not None and report.has_findings else None


def run_claude_hook(
    app_root: Path,
    call: Any,  # boundary: json hook payload
) -> dict[str, object]:
    """Answer Claude Code's PostToolUse: the advisory for the model, a summary for the user."""
    report = report_new_commit(app_root, call["tool_input"]["command"])
    if report is None:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": format_advisory(report),
        },
        "systemMessage": format_summary(report),
    }


def run_antigravity_hook(
    app_root: Path,
    call: Any,  # boundary: json hook payload
) -> dict[str, object]:
    """Answer Antigravity's PostToolUse or PreInvocation.

    Only PreInvocation, which runs before each model call, can add to what the model reads.
    So PostToolUse, which runs after a command, writes the advisory down for it.
    """
    pending = _state_file(app_root, PENDING_ADVISORY)
    if pending is None:
        return {}
    if call["hookEventName"] == "PostToolUse":
        report = report_new_commit(app_root, call["toolCall"]["args"]["CommandLine"])
        if report is not None:
            with pending.open("a", encoding="utf-8") as advisories:
                advisories.write(f"{format_advisory(report)}\n\n")
        return {}
    if not pending.is_file():
        return {}
    advisory = pending.read_text(encoding="utf-8").strip()
    pending.unlink()
    return {"injectSteps": [{"systemMessage": {"systemMessage": advisory}}]}


HOOKS = {"claude": run_claude_hook, "antigravity": run_antigravity_hook}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Flag docs and skills referencing files changed in a commit.",
    )
    parser.add_argument(
        "rev",
        nargs="?",
        default="HEAD",
        help="Git revision to inspect (default: HEAD).",
    )
    parser.add_argument(
        "--hook",
        choices=tuple(HOOKS),
        help="Answer this assistant's hook: its record of the call on stdin, JSON on stdout.",
    )
    args = parser.parse_args(argv)

    if args.hook:
        print(json.dumps(HOOKS[args.hook](APP_ROOT, json.load(sys.stdin))))
        return 0

    report = analyze_commit(APP_ROOT, rev=args.rev)
    if report is None:
        print(f"Could not inspect commit {args.rev!r}.", file=sys.stderr)
        return 1

    if not report.has_findings:
        print(f"No docs or skills flagged for {report.sha[:12]}.")
        return 0

    print(format_advisory(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
