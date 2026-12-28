#!/usr/bin/env python3
"""Post-commit documentation and skill staleness analyzer.

Collects changed code files from a git commit, finds documentation and skill
files referencing those filenames, and cross-references ``skills_metadata.yaml``
to surface potentially stale docs and skills.

Serves three callers from one implementation:
1. Direct CLI (``./dev docs-check [REV]``) — prints human-readable guidance for
   any commit without hook recency or deduplication gates.
2. Claude Code ``PostToolUse`` hook (``.claude/hooks/post-commit-docs.sh``) —
   invoked with ``--format claude-hook --rev <sha>``.
3. Antigravity hooks (``../.agents/hooks.json``) — ``--antigravity-post-tool``
   records a pending marker after a ``git commit`` command, and
   ``--antigravity-pre-invocation`` injects the advisory on the next model call.

See: /docs/tools/AUTOMATIC_DOCS_CHECK.md
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

APP_ROOT = Path(__file__).resolve().parent.parent

CODE_SUFFIXES = frozenset({".py", ".js", ".css", ".sh", ".toml", ".yaml", ".yml"})
MAX_BASENAME_PATTERNS = 20
MAX_LISTED_ITEMS = 15

# Match `git commit` (including `git -C <dir> commit`) at a command-segment
# boundary so compound chains match while plumbing like `git commit-tree` does not.
GIT_COMMIT_RE = re.compile(r"(?:^|[;&|\s])git(?:\s+-C\s+\S+)?\s+commit(?:$|[;&|\s])")

PENDING_MARKER_NAME = "skuel-docs-check-pending"
LAST_CHECKED_NAME = "skuel-docs-check-last"
DEFAULT_ERROR_RECENCY_S = 60
DEFAULT_MAX_AGE_S = 1800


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


def is_git_commit_command(command: str) -> bool:
    """Return True when a shell command invokes ``git commit``."""
    return bool(GIT_COMMIT_RE.search(command))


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


def _resolve_git_dir(repo_root: Path) -> Path | None:
    """Return the absolute git dir for ``repo_root`` (worktree-aware)."""
    raw = _run_git(repo_root, "rev-parse", "--absolute-git-dir")
    return Path(raw) if raw else None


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
    repo_root = app_root.parent
    sha = _run_git(repo_root, "rev-parse", rev)
    if not sha:
        return None

    changed_raw = _run_git(
        repo_root, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", sha
    )
    changed_lines = [line for line in (changed_raw or "").splitlines() if line.strip()]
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

    stat_raw = _run_git(repo_root, "diff-tree", "--root", "--no-commit-id", "--stat", sha) or ""
    stat_lines = [line.strip() for line in stat_raw.splitlines() if line.strip()]
    diff_stat = stat_lines[-1] if stat_lines else ""

    added_raw = _run_git(
        repo_root,
        "diff-tree",
        "--root",
        "--no-commit-id",
        "--diff-filter=A",
        "--name-only",
        "-r",
        sha,
    )
    new_docs = [p for p in (added_raw or "").splitlines() if p.endswith(".md")]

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


def format_claude_hook_output(report: CommitDocsReport | None) -> dict[str, object]:
    """Build the Claude Code PostToolUse JSON payload."""
    if report is None or not report.has_findings:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": format_advisory(report),
        },
        "systemMessage": format_summary(report),
    }


def format_antigravity_hook_output(report: CommitDocsReport | None) -> dict[str, object]:
    """Build the Antigravity PreInvocation protojson payload."""
    if report is None or not report.has_findings:
        return {}
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": format_advisory(report),
                }
            }
        ]
    }


def _read_stdin_json() -> dict[str, object]:
    """Parse JSON from stdin; return empty dict on empty or invalid input."""
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_text_quiet(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_text_quiet(path: Path, value: str) -> None:
    with contextlib.suppress(OSError):
        path.write_text(f"{value}\n", encoding="utf-8")


def handle_antigravity_post_tool(app_root: Path, payload: dict[str, object]) -> dict[str, object]:
    """Record a pending docs-check marker after a ``run_command`` git commit."""
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {}
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {}
    command = args.get("CommandLine")
    if not isinstance(command, str) or not is_git_commit_command(command):
        return {}

    repo_root = app_root.parent
    git_dir = _resolve_git_dir(repo_root)
    head_sha = _run_git(repo_root, "rev-parse", "HEAD")
    if git_dir is None or not head_sha:
        return {}

    if _read_text_quiet(git_dir / LAST_CHECKED_NAME) == head_sha:
        return {}

    head_ts_raw = _run_git(repo_root, "log", "-1", "--format=%ct", head_sha)
    try:
        head_ts = int(head_ts_raw or "0")
    except ValueError:
        head_ts = 0

    head_age = int(time.time()) - head_ts
    max_age = int(os.environ.get("SKUEL_DOCS_CHECK_FALLBACK_AGE_S", str(DEFAULT_MAX_AGE_S)))
    tool_error = payload.get("error")
    if tool_error and head_age > DEFAULT_ERROR_RECENCY_S:
        return {}
    if head_age > max_age:
        return {}

    _write_text_quiet(git_dir / PENDING_MARKER_NAME, head_sha)
    return {}


def handle_antigravity_pre_invocation(app_root: Path) -> dict[str, object]:
    """Consume any pending docs-check marker and emit a PreInvocation injection."""
    repo_root = app_root.parent
    git_dir = _resolve_git_dir(repo_root)
    if git_dir is None:
        return {}

    pending_path = git_dir / PENDING_MARKER_NAME
    if not pending_path.is_file():
        return {}

    pending_sha = _read_text_quiet(pending_path)
    with contextlib.suppress(OSError):
        pending_path.unlink()

    if not pending_sha:
        return {}

    last_path = git_dir / LAST_CHECKED_NAME
    if _read_text_quiet(last_path) == pending_sha:
        return {}

    _write_text_quiet(last_path, pending_sha)
    report = analyze_commit(app_root, rev=pending_sha)
    return format_antigravity_hook_output(report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Flag docs and skills referencing files changed in a commit.",
    )
    parser.add_argument(
        "rev",
        nargs="?",
        default=None,
        help="Git revision to inspect (default: HEAD).",
    )
    parser.add_argument(
        "--rev",
        dest="rev_flag",
        default=None,
        help="Explicit git revision to inspect (overrides positional rev).",
    )
    parser.add_argument(
        "--format",
        choices=("text", "claude-hook", "antigravity-hook"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument(
        "--antigravity-post-tool",
        action="store_true",
        help="Run as Antigravity PostToolUse hook on run_command.",
    )
    parser.add_argument(
        "--antigravity-pre-invocation",
        action="store_true",
        help="Run as Antigravity PreInvocation hook.",
    )
    args = parser.parse_args(argv)

    if args.antigravity_post_tool:
        payload = _read_stdin_json()
        print(json.dumps(handle_antigravity_post_tool(APP_ROOT, payload)))
        return 0

    if args.antigravity_pre_invocation:
        print(json.dumps(handle_antigravity_pre_invocation(APP_ROOT)))
        return 0

    rev = args.rev_flag or args.rev or "HEAD"
    report = analyze_commit(APP_ROOT, rev=rev)

    if args.format == "claude-hook":
        print(json.dumps(format_claude_hook_output(report)))
        return 0

    if args.format == "antigravity-hook":
        print(json.dumps(format_antigravity_hook_output(report)))
        return 0

    if report is None:
        print(f"Could not inspect commit {rev!r}.", file=sys.stderr)
        return 1

    if not report.has_findings:
        print(f"No docs or skills flagged for {report.sha[:12]}.")
        return 0

    print(format_advisory(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
