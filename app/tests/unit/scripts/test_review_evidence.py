"""Tests for scripts/review_evidence.sh — which reviewers have read a PR's head.

The label applier and ``./dev pre-merge`` both stand on this script's answer,
so what it holds is what a label and a merge stand on:

1. A review counts only for the head the PR has now: a Codex verdict for
   another head or base, and a CodeRabbit summary covering an older head, are
   ``none``.
2. Who wrote it counts: a Codex verdict is a User's comment whose FIRST line is
   the marker; CodeRabbit's coverage marker counts only in a comment by its own
   bot account. A comment that quotes either is not a review.
3. CodeRabbit's check alone is no read, and neither is its comment alone: a
   skipped review ends the check, a rate-limited one ends it ``neutral``, and
   the comment keeps the last head it covered.
4. A read that failed is exit 1, never "no review".

Approach: the stub ``gh`` in ``_github_pr_stub`` answers each read from JSON in
the API's shape and runs the script's own ``--jq`` programs on it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.unit.scripts._github_pr_stub import (
    HEAD,
    OLDER_HEAD,
    bot_comment,
    check_run,
    ci_gate,
    coderabbit_run,
    coderabbit_summary,
    coderabbit_summary_body,
    codex_verdict,
    codex_verdict_body,
    kody_comment,
    kody_review,
    kody_run,
    user_comment,
    write_pull_request,
)

APP_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = APP_ROOT / "scripts" / "review_evidence.sh"


def evidence(
    tmp_path: Path, *args: str, head: str = HEAD, base: str = "main"
) -> tuple[int, dict[str, tuple[str, str]], str]:
    """Run the real script; returns (exit code, {reviewer: (state, detail)}, stderr)."""
    result = subprocess.run(
        ["bash", str(SCRIPT), *(args or ("999", head, base))],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "REVIEW_EVIDENCE_RETRY_PAUSE": "0",
        },
        timeout=60,
    )
    rows = {}
    for line in result.stdout.splitlines():
        reviewer, state, detail = line.split("\t")
        rows[reviewer] = (state, detail)
    return result.returncode, rows, result.stderr


class TestCodex:
    def test_a_verdict_for_the_head_and_base_is_a_read(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", comments=[codex_verdict()])
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["codex"][0] == "read"
        assert set(rows) == {"codex", "coderabbit", "kody"}

    @pytest.mark.parametrize(
        ("head", "base"), [(OLDER_HEAD, "main"), (HEAD, "release")], ids=["head", "base"]
    )
    def test_a_verdict_for_another_head_or_base_is_not(
        self, tmp_path: Path, head: str, base: str
    ) -> None:
        write_pull_request(tmp_path / "bin", comments=[codex_verdict(head, base)])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["codex"][0] == "none"

    def test_a_verdict_from_another_merge_base_is_not(self, tmp_path: Path) -> None:
        # The base branch was rewritten under its name: the same head and base
        # name, another diff.
        write_pull_request(tmp_path / "bin", comments=[codex_verdict(merge_base="d" * 40)])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["codex"] == (
            "none",
            f"no verdict comment for {HEAD[:8]} against this base and merge base",
        )

    @pytest.mark.parametrize("association", ["MEMBER", "COLLABORATOR"])
    def test_a_verdict_by_a_member_or_collaborator_is_a_read(
        self, tmp_path: Path, association: str
    ) -> None:
        write_pull_request(tmp_path / "bin", comments=[codex_verdict(association=association)])
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["codex"][0] == "read"

    @pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR"])
    def test_a_verdict_by_anyone_else_is_not(self, tmp_path: Path, association: str) -> None:
        # The repository is public: anyone may comment, and write the marker.
        write_pull_request(tmp_path / "bin", comments=[codex_verdict(association=association)])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["codex"][0] == "none"

    def test_a_comment_that_quotes_the_marker_is_not_a_verdict(self, tmp_path: Path) -> None:
        quoted = user_comment("The verdict was:\n" + codex_verdict_body())
        write_pull_request(tmp_path / "bin", comments=[quoted])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["codex"][0] == "none"

    def test_a_bot_s_comment_is_not_a_verdict(self, tmp_path: Path) -> None:
        posted = bot_comment(codex_verdict_body(), "github-actions[bot]")
        write_pull_request(tmp_path / "bin", comments=[posted])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["codex"][0] == "none"


class TestCodeRabbit:
    def test_a_summary_covering_the_head_with_a_passed_check_is_a_read(
        self, tmp_path: Path
    ) -> None:
        write_pull_request(
            tmp_path / "bin", comments=[coderabbit_summary()], check_runs=[coderabbit_run()]
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"
        assert rows["codex"][0] == "none"

    def test_a_summary_covering_an_older_head_is_not(self, tmp_path: Path) -> None:
        # The check on the new head passed, the comment still covers the old one.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary(OLDER_HEAD)],
            check_runs=[coderabbit_run()],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        state, detail = rows["coderabbit"]
        assert state == "none"
        assert OLDER_HEAD[:8] in detail and HEAD[:8] in detail

    @pytest.mark.parametrize("conclusion", ["neutral", "skipped", "cancelled", "failure"])
    def test_a_check_that_did_not_pass_is_not_a_read(self, tmp_path: Path, conclusion: str) -> None:
        # Rate limited and failed end `neutral`, a paused or skipped review `skipped`.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(conclusion)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        state, detail = rows["coderabbit"]
        assert state == "none"
        assert conclusion in detail

    def test_a_passed_check_with_no_summary_is_not_a_read(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", check_runs=[coderabbit_run()])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"] == ("none", "check run success; no coverage marker on the PR")

    def test_a_summary_with_no_check_on_the_head_is_not_a_read(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", comments=[coderabbit_summary()])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "pending"

    @pytest.mark.parametrize("other", [1000, 9990, 99], ids=["another", "longer", "shorter"])
    def test_a_check_run_for_another_pr_on_the_same_head_is_not_this_pr_s(
        self, tmp_path: Path, other: int
    ) -> None:
        # A check run belongs to the commit; its details link names the PR it reviewed.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(pr=other)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "pending"

    def test_a_summary_last_updated_before_the_run_is_not_a_read(self, tmp_path: Path) -> None:
        # The summary covered this head before; the run that passed since left it alone.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary(updated_minutes_ago=30)],
            check_runs=[coderabbit_run()],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"
        assert "last updated before that run" in rows["coderabbit"][1]

    def test_a_review_still_going_is_running(self, tmp_path: Path) -> None:
        # The comment already names the head; the check has not concluded.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(None, status="in_progress", started_minutes_ago=3)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        state, started = rows["coderabbit"]
        assert state == "running"
        assert started.endswith("Z")

    def test_a_running_review_is_timed_from_its_first_run_for_this_pr(self, tmp_path: Path) -> None:
        # A retry does not restart the wait: its first attempt started it.
        first = coderabbit_run("neutral", started_minutes_ago=39)
        write_pull_request(
            tmp_path / "bin",
            check_runs=[
                ci_gate(started_minutes_ago=40),
                first,
                coderabbit_run(None, status="in_progress", started_minutes_ago=2),
            ],
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("running", first["started_at"])

    def test_a_head_fast_forwarded_to_a_commit_checked_elsewhere_is_not_timed_from_those_checks(
        self, tmp_path: Path
    ) -> None:
        # The PR was open when another branch had this commit checked an hour
        # ago; the PR took it three minutes ago, and its review is running.
        here = coderabbit_run(None, status="in_progress", started_minutes_ago=3)
        write_pull_request(
            tmp_path / "bin",
            check_runs=[
                ci_gate(started_minutes_ago=60),
                coderabbit_run("success", started_minutes_ago=59, pr=1000),
                here,
            ],
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("running", here["started_at"])

    @pytest.mark.parametrize("status", ["queued", None], ids=["queued", "no-run"])
    def test_a_head_no_check_has_started_on_has_no_clock_yet(
        self, tmp_path: Path, status: str | None
    ) -> None:
        # Not the PR's opening, hours ago: the wait has not begun.
        runs = [coderabbit_run(None, status=status, started_minutes_ago=None)] if status else []
        write_pull_request(tmp_path / "bin", check_runs=runs)
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("running" if status else "pending", "")

    def test_a_commit_checked_before_the_pr_was_opened_does_not_move_the_push_back(
        self, tmp_path: Path
    ) -> None:
        # Another PR, or the branch itself, had this commit checked days ago.
        here = coderabbit_run(None, status="in_progress", started_minutes_ago=2)
        write_pull_request(
            tmp_path / "bin",
            check_runs=[ci_gate(started_minutes_ago=3000), here],
            opened_minutes_ago=20,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("running", here["started_at"])

    def test_a_head_force_pushed_back_to_a_checked_commit_is_timed_from_that_push(
        self, tmp_path: Path
    ) -> None:
        again = ci_gate(started_minutes_ago=14)
        write_pull_request(
            tmp_path / "bin",
            check_runs=[ci_gate(started_minutes_ago=100), again],
            head_force_pushed_minutes_ago=15,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", again["started_at"])

    def test_a_check_that_passed_before_the_base_changed_is_not_a_read(
        self, tmp_path: Path
    ) -> None:
        # Its marker names no base: a retarget or a rewritten base is another diff.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=30, completed_minutes_ago=20)],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"
        assert "check run success (started before the base changed)" in rows["coderabbit"][1]

    def test_a_check_that_started_before_the_base_changed_and_ended_after_is_not_a_read(
        self, tmp_path: Path
    ) -> None:
        # It was reviewing the old diff when the base moved under it.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=10, completed_minutes_ago=2)],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"

    def test_a_check_that_passed_after_the_base_changed_is_a_read(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=4, completed_minutes_ago=2)],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"

    def test_the_latest_check_run_on_the_head_decides(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[
                coderabbit_run("success", started_minutes_ago=20),
                coderabbit_run(None, status="in_progress", started_minutes_ago=1),
            ],
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"][0] == "running"

    def test_a_queued_retry_with_no_start_yet_is_the_latest_run(self, tmp_path: Path) -> None:
        # Creation order decides: a retry that has not started has no start to sort by.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[
                coderabbit_run("neutral", started_minutes_ago=20),
                coderabbit_run(None, status="queued", started_minutes_ago=None),
            ],
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"][0] == "running"

    def test_coverage_of_any_other_kind_is_not_a_read(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary(kind="skipped")],
            check_runs=[coderabbit_run()],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"

    def test_a_marker_quoted_by_a_user_is_not_a_read(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[user_comment(coderabbit_summary_body())],
            check_runs=[coderabbit_run()],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"

    @pytest.mark.parametrize(
        "marker",
        [
            "<!-- final_review_risk_coverage:{not json} -->",
            '<!-- final_review_risk_coverage:{"coveredCommitId":7,"kind":"reviewed"} -->',
            '<!-- final_review_risk_coverage:["' + HEAD + '"] -->',
        ],
        ids=["not-json", "sha-not-a-string", "not-an-object"],
    )
    def test_a_marker_in_another_shape_is_none_not_an_error(
        self, tmp_path: Path, marker: str
    ) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[bot_comment(marker, "coderabbitai[bot]")],
            check_runs=[coderabbit_run()],
        )
        code, rows, stderr = evidence(tmp_path)
        assert code == 5, stderr
        assert rows["coderabbit"][0] == "none"

    def test_a_long_thread_is_read(self, tmp_path: Path) -> None:
        # Comment bodies do not travel as arguments: 400 KB of them is read.
        padding = [user_comment("x" * 200_000) for _ in range(2)]
        write_pull_request(
            tmp_path / "bin",
            comments=[*padding, coderabbit_summary()],
            check_runs=[coderabbit_run()],
        )
        code, rows, stderr = evidence(tmp_path)
        assert code == 0, stderr
        assert rows["coderabbit"][0] == "read"


class TestKody:
    def test_not_summoned_is_none(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", check_runs=[kody_run("skipped")])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    def test_a_clean_run_on_the_head_is_a_read(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin", comments=[kody_comment()], check_runs=[kody_run("success")]
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["kody"][0] == "read"

    def test_a_clean_run_with_no_comment_of_its_own_on_this_pr_is_not(self, tmp_path: Path) -> None:
        # A check run belongs to the commit, and two PRs can share a commit.
        write_pull_request(
            tmp_path / "bin",
            comments=[user_comment("Kody Review Complete", "kody-ai[bot]")],
            check_runs=[kody_run("success")],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    @pytest.mark.parametrize("created_minutes_ago", [60, 0], ids=["before", "after"])
    def test_a_clean_run_needs_the_comment_kody_opened_during_it(
        self, tmp_path: Path, created_minutes_ago: int
    ) -> None:
        # Another PR with the same head was reviewed; this PR holds only a Kody
        # comment from another time.
        write_pull_request(
            tmp_path / "bin",
            comments=[kody_comment(created_minutes_ago=created_minutes_ago)],
            check_runs=[kody_run("success", completed_minutes_ago=3)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    def test_a_review_from_before_the_base_changed_is_not(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            reviews=[kody_review("COMMENTED", submitted_minutes_ago=20)],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    def test_a_clean_run_from_before_the_base_changed_is_not(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[kody_comment(created_minutes_ago=25)],
            check_runs=[
                check_run("kody-ai", "success", started_minutes_ago=26, completed_minutes_ago=20)
            ],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    def test_a_review_on_the_head_is_a_read(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", reviews=[kody_review("COMMENTED")])
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["kody"][0] == "read"

    def test_a_review_of_an_older_head_is_not(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", reviews=[kody_review("COMMENTED", OLDER_HEAD)])
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    def test_changes_requested_is_blocking_and_not_a_read(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            reviews=[kody_review("CHANGES_REQUESTED", OLDER_HEAD)],
            check_runs=[kody_run("success")],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "blocking"


class TestReads:
    def test_every_attempt_of_a_check_is_read(self, tmp_path: Path) -> None:
        # GitHub answers only the newest run per check name unless asked for all.
        write_pull_request(tmp_path / "bin")
        evidence(tmp_path)
        calls = (tmp_path / "bin" / "gh.calls").read_text()
        assert f"commits/{HEAD}/check-runs?filter=all&per_page=100" in calls

    def test_no_reviewer_is_exit_5_with_a_row_each(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin")
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert {name: state for name, (state, _) in rows.items()} == {
            "codex": "none",
            "coderabbit": "pending",
            "kody": "none",
        }

    @pytest.mark.parametrize(
        "file",
        [
            "comments.json",
            "check_runs.json",
            "reviews.json",
            "events.json",
            "compare.json",
            "pr.json",
        ],
    )
    def test_a_failed_read_is_exit_1_not_no_review(self, tmp_path: Path, file: str) -> None:
        write_pull_request(
            tmp_path / "bin", comments=[codex_verdict()], check_runs=[coderabbit_run()]
        )
        (tmp_path / "bin" / f"fail.{file}").write_text("")
        code, rows, stderr = evidence(tmp_path)
        assert code == 1
        assert rows == {}
        assert "could not read" in stderr

    @pytest.mark.parametrize(
        "args",
        [(), ("999",), ("999", HEAD), ("999", HEAD[:12], "main"), ("x", HEAD, "main")],
        ids=["bare", "pr-only", "no-base", "short-sha", "pr-not-a-number"],
    )
    def test_usage_is_exit_1(self, tmp_path: Path, args: tuple[str, ...]) -> None:
        write_pull_request(tmp_path / "bin", comments=[codex_verdict()])
        result = subprocess.run(
            ["bash", str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
            timeout=60,
        )
        assert result.returncode == 1
        assert "usage:" in result.stderr
        assert result.stdout == ""
