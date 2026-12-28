"""Tests for the shared post-commit docs staleness checker and hook adapters."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from post_commit_docs_check import (  # type: ignore[import-not-found]
    CommitDocsReport,
    analyze_commit,
    find_flagged_skills,
    find_referencing_docs,
    format_antigravity_hook_output,
    format_claude_hook_output,
    handle_antigravity_post_tool,
    handle_antigravity_pre_invocation,
    is_git_commit_command,
)


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def _init_sample_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Create a minimal repo with ``app/`` layout and one commit touching a code file."""
    repo = tmp_path / "repo"
    app_root = repo / "app"
    (app_root / "core" / "services").mkdir(parents=True)
    (app_root / "docs" / "patterns").mkdir(parents=True)
    (app_root / ".claude" / "skills" / "demo-skill").mkdir(parents=True)

    (app_root / "core" / "services" / "sample_service.py").write_text("x = 1\n", encoding="utf-8")
    (app_root / "docs" / "patterns" / "SAMPLE.md").write_text(
        "See `sample_service.py` for details.\n", encoding="utf-8"
    )
    (app_root / "GEMINI.md").write_text(
        "Router mentioning `sample_service.py`.\n", encoding="utf-8"
    )
    (app_root / ".claude" / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo.\n---\n\nMentions `sample_service.py`.\n",
        encoding="utf-8",
    )
    (app_root / ".claude" / "skills" / "skills_metadata.yaml").write_text(
        "skills:\n  - name: demo-skill\n    primary_docs:\n      - /docs/patterns/SAMPLE.md\n",
        encoding="utf-8",
    )

    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "Add sample service and docs")
    return repo, app_root


class TestGitCommitMatcher:
    def test_matches_direct_and_chained_git_commit(self) -> None:
        assert is_git_commit_command("git commit -m 'msg'")
        assert is_git_commit_command("git -C /home/mike/skuel commit -m 'msg'")
        assert is_git_commit_command("git add . && git commit -m 'msg'")
        assert is_git_commit_command("echo hi; git commit --amend")
        assert is_git_commit_command("TZ=UTC git commit -m 'line1\nline2'")
        assert is_git_commit_command("git add . &&\ngit commit -m 'msg'")
        assert is_git_commit_command("git add .\n\ngit commit -m 'msg'")
        assert is_git_commit_command("(echo ok)\ngit commit -m 'msg'")

    def test_ignores_non_commit_commands(self) -> None:
        assert not is_git_commit_command("git status")
        assert not is_git_commit_command("git log -5")
        assert not is_git_commit_command("git commit-tree abc")
        assert not is_git_commit_command('rg "git commit" app/')


class TestDocAndSkillDiscovery:
    def test_escapes_dots_in_filenames(self, tmp_path: Path) -> None:
        app_root = tmp_path / "app"
        (app_root / "docs").mkdir(parents=True)
        (app_root / "docs" / "real.md").write_text("Uses foo.py\n", encoding="utf-8")
        (app_root / "docs" / "false.md").write_text("Uses fooxpy\n", encoding="utf-8")

        hits = find_referencing_docs(app_root, ["app/core/foo.py"])
        assert hits == ["docs/real.md"]

    def test_scans_gemini_md_and_flags_skills(self, tmp_path: Path) -> None:
        _repo, app_root = _init_sample_repo(tmp_path)
        report = analyze_commit(app_root, rev="HEAD")
        assert report is not None
        assert report.has_findings
        assert "GEMINI.md" in report.referencing_docs
        assert "docs/patterns/SAMPLE.md" in report.referencing_docs
        assert ".claude/skills/demo-skill/SKILL.md" in report.referencing_docs
        assert any("@demo-skill" in s for s in report.flagged_skills)

    def test_flags_skill_via_primary_doc(self, tmp_path: Path) -> None:
        app_root = tmp_path / "app"
        (app_root / ".claude" / "skills").mkdir(parents=True)
        (app_root / ".claude" / "skills" / "skills_metadata.yaml").write_text(
            "skills:\n  - name: alpha\n    primary_docs:\n      - /docs/A.md\n",
            encoding="utf-8",
        )
        flagged = find_flagged_skills(app_root, ["docs/A.md"])
        assert flagged == ["  - @alpha (primary doc A.md references changed files)"]

    def test_rejects_invalid_revisions(self, tmp_path: Path) -> None:
        _repo, app_root = _init_sample_repo(tmp_path)
        assert analyze_commit(app_root, rev="0" * 40) is None
        assert analyze_commit(app_root, rev="does-not-exist") is None
        assert analyze_commit(app_root, rev="app/GEMINI.md") is None
        assert analyze_commit(app_root, rev="--all") is None
        assert analyze_commit(app_root, rev="") is None

    def test_inspects_merge_commit_against_first_parent(self, tmp_path: Path) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        default_branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")

        # Create a side branch modifying the code file and adding a new doc.
        _git(repo, "checkout", "-b", "feature")
        (app_root / "core" / "services" / "sample_service.py").write_text(
            "x = 2\n", encoding="utf-8"
        )
        (app_root / "docs" / "patterns" / "NEW_DOC.md").write_text("# New\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "Update sample service on feature")

        # Diverge the default branch with a code file that must NOT leak into the
        # merge commit's first-parent diff (it appears only in the second-parent diff).
        _git(repo, "checkout", default_branch)
        (app_root / "core" / "services" / "main_only.py").write_text("y = 1\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "Add main-only code on main")

        _git(repo, "merge", "--no-ff", "feature", "-m", "Merge feature")

        report = analyze_commit(app_root, rev="HEAD")
        assert report is not None
        assert report.has_findings
        assert "app/core/services/sample_service.py" in report.changed_files
        assert "app/core/services/main_only.py" not in report.changed_files
        assert "app/docs/patterns/NEW_DOC.md" in report.new_docs
        assert "docs/patterns/SAMPLE.md" in report.referencing_docs
        assert report.diff_stat != ""


class TestHookFormatsAndRoundTrip:
    def test_claude_and_antigravity_formats_match_contract(self) -> None:
        report = CommitDocsReport(
            sha="abcdef1234567890",
            diff_stat="1 file changed",
            changed_files=("app/core/x.py",),
            new_docs=(),
            referencing_docs=("docs/X.md",),
            flagged_skills=("  - @demo (primary doc X.md references changed files)",),
        )
        claude = format_claude_hook_output(report)
        assert "hookSpecificOutput" in claude
        assert "systemMessage" in claude

        ag = format_antigravity_hook_output(report)
        assert "injectSteps" in ag
        steps = ag["injectSteps"]
        assert isinstance(steps, list) and len(steps) == 1
        assert "POST-COMMIT DOCS CHECK" in steps[0]["systemMessage"]["systemMessage"]

    def test_empty_report_emits_empty_objects(self) -> None:
        empty = CommitDocsReport(
            sha="abcdef1234567890",
            diff_stat="",
            changed_files=(),
            new_docs=(),
            referencing_docs=(),
            flagged_skills=(),
        )
        assert format_claude_hook_output(empty) == {}
        assert format_antigravity_hook_output(empty) == {}

    def test_antigravity_post_tool_and_pre_invocation_dedupe_round_trip(
        self, tmp_path: Path
    ) -> None:
        _repo, app_root = _init_sample_repo(tmp_path)

        # Non-commit tool call writes no pending marker.
        assert (
            handle_antigravity_post_tool(
                app_root, {"toolCall": {"args": {"CommandLine": "git status"}}}
            )
            == {}
        )
        assert handle_antigravity_pre_invocation(app_root) == {}

        # Commit tool call writes pending marker; next PreInvocation injects once.
        assert (
            handle_antigravity_post_tool(
                app_root,
                {"toolCall": {"args": {"CommandLine": "git add . && git commit -m 'test'"}}},
            )
            == {}
        )
        first = handle_antigravity_pre_invocation(app_root)
        assert "injectSteps" in first

        # Subsequent PreInvocation and duplicate PostToolUse on same HEAD stay silent.
        assert handle_antigravity_pre_invocation(app_root) == {}
        assert (
            handle_antigravity_post_tool(
                app_root,
                {"toolCall": {"args": {"CommandLine": "git commit -m 'noop'"}}},
            )
            == {}
        )
        assert handle_antigravity_pre_invocation(app_root) == {}

    def test_ignores_commits_targeting_another_worktree(self, tmp_path: Path) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        other_wt = tmp_path / "other-worktree"
        _git(repo, "worktree", "add", "-b", "other-branch", str(other_wt))

        # Committing inside the other worktree via -C or cd must not mark this worktree.
        for cmd in (
            f"git -C {other_wt} commit -m 'other'",
            f"cd {other_wt} && git commit -m 'other'",
            f"cd {other_wt}\ngit commit -m 'other'",
            "GIT_DIR=/tmp/elsewhere git commit -m 'other'",
        ):
            handle_antigravity_post_tool(
                app_root,
                {"cwd": str(app_root), "toolCall": {"args": {"CommandLine": cmd}}},
            )
            assert handle_antigravity_pre_invocation(app_root) == {}, f"should skip: {cmd}"

        # A commit targeting a subdirectory of this worktree via -C registers cleanly.
        handle_antigravity_post_tool(
            app_root,
            {
                "cwd": str(tmp_path),
                "toolCall": {"args": {"CommandLine": f"git -C {app_root} commit -m 'here'"}},
            },
        )
        injected = handle_antigravity_pre_invocation(app_root)
        assert "injectSteps" in injected

    def test_resolves_commit_target_from_tool_arg_cwd(self, tmp_path: Path) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        other_wt = tmp_path / "other-worktree"
        _git(repo, "worktree", "add", "-b", "other-branch-cwd", str(other_wt))

        # Selecting the other worktree via toolCall.args.Cwd must skip this worktree.
        handle_antigravity_post_tool(
            app_root,
            {
                "cwd": str(app_root),
                "toolCall": {
                    "args": {"CommandLine": "git commit -m 'other'", "Cwd": str(other_wt)}
                },
            },
        )
        assert handle_antigravity_pre_invocation(app_root) == {}

        # Selecting this worktree solely via toolCall.args.Cwd registers cleanly.
        handle_antigravity_post_tool(
            app_root,
            {
                "cwd": str(other_wt),
                "toolCall": {"args": {"CommandLine": "git commit -m 'here'", "Cwd": str(app_root)}},
            },
        )
        injected = handle_antigravity_pre_invocation(app_root)
        assert "injectSteps" in injected
