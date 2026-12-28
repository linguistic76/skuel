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
import shlex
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

ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_GIT_VALUE_OPTS = frozenset({"-c", "--namespace", "--super-prefix", "--config-env"})
_GIT_REPO_OVERRIDE_OPTS = frozenset({"--git-dir", "--work-tree"})
_PUNCT_CHARS = frozenset(";&|()\n")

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


def _resolve_dir_step(base: Path | None, raw_path: str) -> Path | None:
    """Resolve ``raw_path`` against ``base``; return None for dynamic shell tokens."""
    if not raw_path or "$" in raw_path or "`" in raw_path:
        return None
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    if base is None:
        return None
    return (base / candidate).resolve()


def _parse_git_segment(
    segment: list[str],
    current_dir: Path | None,
    env_overrides_repo: bool,
) -> tuple[bool, Path | None]:
    """Return ``(is_commit, target_dir)`` for a single ``git ...`` command segment."""
    target_dir = None if env_overrides_repo else current_dir
    i = 1
    while i < len(segment):
        tok = segment[i]
        if tok == "-C" and i + 1 < len(segment):
            target_dir = _resolve_dir_step(target_dir, segment[i + 1])
            i += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            target_dir = _resolve_dir_step(target_dir, tok[2:])
            i += 1
            continue
        if tok in _GIT_REPO_OVERRIDE_OPTS:
            target_dir = None
            i += 2
            continue
        if tok.startswith(("--git-dir=", "--work-tree=")):
            target_dir = None
            i += 1
            continue
        if tok in _GIT_VALUE_OPTS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return (tok == "commit", target_dir)
    return (False, None)


def _extract_git_commit_targets(command: str, default_cwd: Path | None) -> list[Path | None]:
    """Extract target directories for each ``git commit`` invocation in ``command``.

    Tracks ``cd`` commands, subshell ``( ... )`` scopes, and ``git -C <dir>``
    flags. Entries whose target worktree cannot be resolved statically (shell
    variables, ``cd -``, explicit ``--git-dir``/``--work-tree``/``GIT_DIR``) are
    recorded as ``None`` so callers never attribute them to the wrong worktree.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return []

    current_dir: Path | None = default_cwd.resolve() if default_cwd is not None else None
    dir_stack: list[Path | None] = []
    commit_targets: list[Path | None] = []
    segment: list[str] = []

    def flush_segment() -> None:
        nonlocal current_dir
        if not segment:
            return
        env_overrides_repo = False
        idx = 0
        while idx < len(segment) and ENV_ASSIGN_RE.match(segment[idx]):
            name = segment[idx].split("=", 1)[0]
            if name in {"GIT_DIR", "GIT_WORK_TREE"}:
                env_overrides_repo = True
            idx += 1
        cmd_tokens = segment[idx:]
        segment.clear()
        if not cmd_tokens:
            return

        cmd = cmd_tokens[0]
        if cmd == "cd":
            cd_args = [t for t in cmd_tokens[1:] if t not in {"--", "-L", "-P"}]
            if not cd_args:
                current_dir = Path.home().resolve()
            elif cd_args[0] == "-":
                current_dir = None
            else:
                current_dir = _resolve_dir_step(current_dir, cd_args[0])
            return

        if cmd == "git" or Path(cmd).name == "git":
            is_commit, target_dir = _parse_git_segment(cmd_tokens, current_dir, env_overrides_repo)
            if is_commit:
                commit_targets.append(target_dir)

    for tok in tokens:
        if tok and all(ch in _PUNCT_CHARS for ch in tok):
            for ch in tok:
                if ch == "(":
                    flush_segment()
                    dir_stack.append(current_dir)
                elif ch == ")":
                    flush_segment()
                    if dir_stack:
                        current_dir = dir_stack.pop()
                else:
                    flush_segment()
        else:
            segment.append(tok)
    flush_segment()

    return commit_targets


def is_git_commit_command(command: str) -> bool:
    """Return True when a shell command invokes ``git commit``."""
    return bool(_extract_git_commit_targets(command, Path.cwd()))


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


def _targets_worktree(target_dir: Path | None, repo_root: Path) -> bool:
    """Return True when ``target_dir`` resolves to the same git worktree as ``repo_root``."""
    if target_dir is None or not target_dir.is_dir():
        return False
    toplevel = _run_git(target_dir, "rev-parse", "--show-toplevel")
    if not toplevel:
        return False
    return Path(toplevel).resolve() == repo_root.resolve()


def handle_antigravity_post_tool(app_root: Path, payload: dict[str, object]) -> dict[str, object]:
    """Record a pending docs-check marker after a ``run_command`` git commit."""
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {}
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {}
    command = args.get("CommandLine")
    if not isinstance(command, str):
        return {}

    repo_root = app_root.parent.resolve()
    hook_cwd_raw = payload.get("cwd")
    hook_cwd = (
        Path(hook_cwd_raw).resolve()
        if isinstance(hook_cwd_raw, str) and hook_cwd_raw
        else repo_root
    )
    arg_cwd_raw = args.get("Cwd")
    if isinstance(arg_cwd_raw, str) and arg_cwd_raw:
        default_cwd = _resolve_dir_step(hook_cwd, arg_cwd_raw)
    else:
        default_cwd = hook_cwd
    commit_targets = _extract_git_commit_targets(command, default_cwd)
    if not any(_targets_worktree(target, repo_root) for target in commit_targets):
        return {}

    git_dir = _resolve_git_dir(repo_root)
    head_sha = _run_git(repo_root, "rev-parse", "--verify", "HEAD^{commit}")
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
