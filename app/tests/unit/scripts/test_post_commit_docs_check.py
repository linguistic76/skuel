"""Tests for the post-commit docs check and for how each assistant is told about a commit."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT / "app" / "scripts"))

from post_commit_docs_check import (  # type: ignore[import-not-found]  # noqa: E402
    analyze_commit,
    find_flagged_skills,
    find_referencing_docs,
    newest_commit_made_here,
)

# What wires the check into each assistant. The hook tests run these files themselves.
WIRING = (
    ".agents/hooks.json",
    "app/.claude/settings.json",
    "app/.claude/hooks/post-commit-docs.sh",
    "app/scripts/post_commit_docs_check.py",
)


@pytest.fixture(autouse=True)
def _own_git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Commit as a test user in every repository, whatever this machine's git config says."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")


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
    for rel in WIRING:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / rel, repo / rel)

    _git(repo, "init", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "Add sample service and docs")
    return repo, app_root


class TestNewestCommitMadeHere:
    """Git names the commit, so how the command was written does not matter."""

    @pytest.mark.parametrize(
        "command",
        [
            pytest.param(
                "git add -A  # stage it\ngit commit --allow-empty -m new", id="after-a-comment"
            ),
            pytest.param(
                "git commit --allow-empty -m new && git switch -c later HEAD~1",
                id="then-another-branch",
            ),
            pytest.param('D=.; git -C "$D" commit --allow-empty -m new', id="folder-in-a-variable"),
            pytest.param(
                "echo 'git commit --allow-empty -m new' > ../run.sh; bash ../run.sh",
                id="inside-a-script",
            ),
            pytest.param("git commit --amend -m new", id="amended"),
        ],
    )
    def test_names_a_commit_made_in_this_worktree(self, tmp_path: Path, command: str) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        subprocess.run(["bash", "-c", command], cwd=repo, check=True, capture_output=True)

        sha = newest_commit_made_here(app_root)
        assert sha is not None
        assert _git(repo, "log", "-1", "--format=%s", sha) == "new"

    @pytest.mark.parametrize(
        "command",
        [
            pytest.param("git log --grep=commit", id="only-mentions-one"),
            pytest.param("git commit -m 'nothing staged' || true", id="commit-that-failed"),
            pytest.param("git switch -c later && git switch main", id="checkout"),
            pytest.param(
                "git worktree add -b other ../wt && git -C ../wt commit --allow-empty -m other",
                id="in-another-worktree",
            ),
            pytest.param(
                "git init ../other && "
                'GIT_DIR=../other/.git git -C "$PWD" commit --allow-empty -m other',
                id="in-another-repository",
            ),
        ],
    )
    def test_no_other_command_changes_the_answer(self, tmp_path: Path, command: str) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        before = newest_commit_made_here(app_root)
        subprocess.run(["bash", "-c", command], cwd=repo, check=True, capture_output=True)

        assert before is not None
        assert newest_commit_made_here(app_root) == before

    def test_an_old_commit_is_not_offered(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00Z")
        _repo, app_root = _init_sample_repo(tmp_path)
        assert newest_commit_made_here(app_root) is None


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
        _git(repo, "checkout", "main")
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


def _run_hook(command: str, cwd: Path, payload: dict[str, object]) -> dict[str, object]:
    completed = subprocess.run(
        ["sh", "-c", command],
        cwd=cwd,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    output = json.loads(completed.stdout)
    assert isinstance(output, dict)
    return output


def _told_by_claude_hook(repo: Path, command: str) -> object:
    """Return what Claude Code would show the model after running ``command``, or None."""
    settings = json.loads((repo / "app/.claude/settings.json").read_text(encoding="utf-8"))
    hook = settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    output: dict = _run_hook(
        hook, repo / "app", {"tool_name": "Bash", "tool_input": {"command": command}}
    )
    return output["hookSpecificOutput"]["additionalContext"] if output else None


def _told_by_antigravity_hooks(repo: Path, command: str) -> object:
    """Return what Antigravity would show the model at the call after ``command``, or None."""
    config = json.loads((repo / ".agents/hooks.json").read_text(encoding="utf-8"))
    hooks = config["post-commit-docs"]
    tool_call = {"name": "run_command", "args": {"CommandLine": command}}
    after_command = hooks["PostToolUse"][0]["hooks"][0]["command"]
    assert _run_hook(after_command, repo / ".agents", {"toolCall": tool_call}) == {}

    before_model_call = hooks["PreInvocation"][0]["command"]
    output: dict = _run_hook(before_model_call, repo / ".agents", {"invocationNum": 1})
    return output["injectSteps"][0]["systemMessage"]["systemMessage"] if output else None


@pytest.mark.parametrize("told", [_told_by_claude_hook, _told_by_antigravity_hooks])
class TestEachAssistantsHook:
    """The wiring files, run as each assistant runs them."""

    def test_reports_a_commit_once(
        self, tmp_path: Path, told: Callable[[Path, str], object]
    ) -> None:
        repo, _app_root = _init_sample_repo(tmp_path)

        assert told(repo, "git status") is None
        assert "docs/patterns/SAMPLE.md" in str(told(repo, "git commit -m 'Add sample'"))
        assert told(repo, "git log --grep=commit") is None

    def test_is_silent_about_a_commit_that_flags_nothing(
        self, tmp_path: Path, told: Callable[[Path, str], object]
    ) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        (app_root / "docs" / "patterns" / "SAMPLE.md").write_text("Reworded.\n", encoding="utf-8")
        _git(repo, "commit", "-am", "Reword a doc")

        assert told(repo, "git commit -am 'Reword a doc'") is None

    def test_does_not_repeat_what_the_other_assistant_was_told(
        self, tmp_path: Path, told: Callable[[Path, str], object]
    ) -> None:
        repo, _app_root = _init_sample_repo(tmp_path)

        assert told(repo, "git commit -m 'Add sample'") is not None
        for other in (_told_by_claude_hook, _told_by_antigravity_hooks):
            assert other(repo, "git commit -m 'Add sample'") is None
