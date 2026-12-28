"""Tests for the post-commit docs check and for what each assistant is told after a commit."""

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


def _git(repo: Path, *args: str, **env: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **env},
    )
    return completed.stdout.strip()


def _init_sample_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Create a minimal repo with ``app/`` layout and one commit, years old, adding a code file."""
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
    _git(
        repo,
        "commit",
        "-m",
        "Add sample service and docs",
        GIT_COMMITTER_DATE="2020-01-01T00:00:00Z",
    )
    return repo, app_root


def _change_the_service(app_root: Path) -> None:
    """Change, without a commit, the code file the sample docs mention."""
    with (app_root / "core" / "services" / "sample_service.py").open("a", encoding="utf-8") as code:
        code.write("x += 1\n")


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


def _shell(repo: Path, command: str) -> str:
    """Run a command as an assistant's shell does and return what it printed."""
    completed = subprocess.run(
        ["bash", "-c", command], cwd=repo, capture_output=True, text=True, check=True
    )
    return completed.stdout


def _answer(hook: str, cwd: Path, call: dict) -> dict:
    """Run a wired hook command with the assistant's record of the call on stdin."""
    completed = subprocess.run(
        ["sh", "-c", hook],
        cwd=cwd,
        input=json.dumps(call),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout)


def _claude_runs(repo: Path, command: str) -> str | None:
    """Run a command and its hook as Claude Code does; return what the model is told."""
    settings = json.loads((repo / "app/.claude/settings.json").read_text(encoding="utf-8"))
    call = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "Commit, as the user asked"},
        "tool_response": {"stdout": _shell(repo, command), "stderr": ""},
    }
    hook = settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    answer = _answer(hook, repo / "app", call)
    return answer["hookSpecificOutput"]["additionalContext"] if answer else None


def _antigravity_hooks(repo: Path) -> dict:
    config = json.loads((repo / ".agents/hooks.json").read_text(encoding="utf-8"))
    return config["post-commit-docs"]


def _antigravity_after_command(repo: Path, command: str) -> None:
    """Run a command and the hook after it, which can tell the model nothing."""
    call = {
        "hookEventName": "PostToolUse",
        "lastUserInput": "Commit this.",
        "result": f"Command output:\n{_shell(repo, command)}",
        "toolCall": {"name": "run_command", "args": {"CommandLine": command}},
    }
    hook = _antigravity_hooks(repo)["PostToolUse"][0]["hooks"][0]["command"]
    assert _answer(hook, repo / ".agents", call) == {}


def _antigravity_before_model_call(repo: Path) -> str | None:
    """Run the hook before a model call; return what it adds for the model to read."""
    call = {"hookEventName": "PreInvocation", "lastUserInput": "Commit this."}
    hook = _antigravity_hooks(repo)["PreInvocation"][0]["command"]
    answer = _answer(hook, repo / ".agents", call)
    return answer["injectSteps"][0]["systemMessage"]["systemMessage"] if answer else None


def _antigravity_runs(repo: Path, command: str) -> str | None:
    """Run a command and both hooks as Antigravity does; return what the model is told."""
    _antigravity_after_command(repo, command)
    return _antigravity_before_model_call(repo)


@pytest.mark.parametrize("runs", [_claude_runs, _antigravity_runs])
class TestEachAssistantsHook:
    """The real wiring files, given the record each assistant sends them."""

    @pytest.mark.parametrize(
        "command",
        [
            pytest.param("git add -A  # stage it\ngit commit -m new", id="after-a-comment"),
            pytest.param(
                "git commit -am new && git switch -c later HEAD~1", id="then-another-branch"
            ),
            pytest.param('D=.; git -C "$D" commit -am new', id="folder-in-a-variable"),
            pytest.param("git commit -a --amend -m new", id="amended"),
        ],
    )
    def test_tells_of_a_commit_once(
        self, tmp_path: Path, runs: Callable[[Path, str], str | None], command: str
    ) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        _change_the_service(app_root)

        told = runs(repo, command)
        assert told is not None
        assert f"Commit: {_git(repo, 'rev-parse', 'main')[:12]}" in told
        assert "docs/patterns/SAMPLE.md" in told
        assert runs(repo, "git log --grep=commit") is None

    @pytest.mark.parametrize(
        "command",
        [
            pytest.param("git log --grep=commit", id="only-mentions-one"),
            pytest.param("git commit -m 'nothing staged' || true", id="commit-that-failed"),
            pytest.param("git switch -c commit-later && git switch main", id="checkout"),
            pytest.param(
                "git worktree add -b other ../wt && "
                "echo 'x = 2' > ../wt/app/core/services/sample_service.py && "
                "git -C ../wt commit -am other",
                id="in-another-worktree",
            ),
            pytest.param(
                "git init ../other && export GIT_DIR=../other/.git && "
                'git -C "$PWD" add app && git -C "$PWD" commit -m other',
                id="in-another-repository",
            ),
        ],
    )
    def test_is_silent_when_no_commit_was_made_here(
        self, tmp_path: Path, runs: Callable[[Path, str], str | None], command: str
    ) -> None:
        repo, _app_root = _init_sample_repo(tmp_path)
        assert runs(repo, command) is None

    def test_does_not_bring_up_a_commit_made_by_hand(
        self, tmp_path: Path, runs: Callable[[Path, str], str | None]
    ) -> None:
        """Only the command counts: git's own output mentions commits all the time."""
        repo, app_root = _init_sample_repo(tmp_path)
        _change_the_service(app_root)
        _git(repo, "commit", "-am", "By hand")

        assert "commit" in _shell(repo, "git status")
        assert runs(repo, "git status") is None

    def test_is_silent_about_a_commit_that_flags_nothing(
        self, tmp_path: Path, runs: Callable[[Path, str], str | None]
    ) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        (app_root / "docs" / "patterns" / "SAMPLE.md").write_text("Reworded.\n", encoding="utf-8")

        assert runs(repo, "git commit -am 'Reword a doc'") is None

    def test_does_not_repeat_what_the_other_assistant_was_told(
        self, tmp_path: Path, runs: Callable[[Path, str], str | None]
    ) -> None:
        repo, app_root = _init_sample_repo(tmp_path)
        _change_the_service(app_root)

        assert runs(repo, "git commit -am new") is not None
        for other in (_claude_runs, _antigravity_runs):
            assert other(repo, "git log --grep=commit") is None


def test_antigravity_is_told_of_each_commit_its_commands_made(tmp_path: Path) -> None:
    """What happens before the next model call changes neither which commits nor how many."""
    repo, app_root = _init_sample_repo(tmp_path)
    made = []
    for message in ("first", "second"):
        _change_the_service(app_root)
        _antigravity_after_command(repo, f"git commit -am {message}")
        made.append(_git(repo, "rev-parse", "HEAD"))
    _change_the_service(app_root)
    _git(repo, "commit", "-am", "By hand")

    told = _antigravity_before_model_call(repo)
    assert told is not None
    assert [sha for sha in made if f"Commit: {sha[:12]}" not in told] == []
    assert _git(repo, "rev-parse", "HEAD")[:12] not in told
