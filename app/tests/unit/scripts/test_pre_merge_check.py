"""Tests for scripts/pre_merge_check.sh (the ``./dev pre-merge`` check).

What these hold
---------------
1. A merge stands on a review of the head the PR has now, whichever reviewer
   read it: a Codex verdict, CodeRabbit's read (the fallback when Codex gives
   none), or a summoned Kody's verdict. A green gate or a label with no review
   of the head behind it is not ready.
2. CodeRabbit is the second reviewer: a review of the head still running is
   waited on, up to a bound; no read at all is a warning, never a block, so a
   rate-limited or paused CodeRabbit cannot hold a merge that Codex read.
3. Kody reviews only when summoned: nothing asks for it, and its
   CHANGES_REQUESTED still fails.
4. A read that failed is a failure of the check, never a pass.

Approach: the stub ``gh`` in ``_github_pr_stub`` answers each read from JSON in
the API's shape and runs the scripts' own ``--jq`` programs on it; the real
``pre_merge_check.sh`` and ``review_evidence.sh`` run unmodified.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.unit.scripts._github_pr_stub import (
    OLDER_HEAD,
    CheckRun,
    Comment,
    Review,
    check_run,
    ci_gate,
    coderabbit_run,
    coderabbit_summary,
    codex_verdict,
    kody_comment,
    kody_review,
    kody_run,
    write_pull_request,
)

APP_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = APP_ROOT / "scripts" / "pre_merge_check.sh"


def run_pre_merge(
    tmp_path: Path,
    *,
    comments: list[Comment] | None = None,
    check_runs: list[CheckRun] | None = None,
    reviews: list[Review] | None = None,
    labels: list[str] | None = None,
    gate: str | None = "success",
    ci: str | None = "success",
    failing_read: str | None = None,
    pushed_minutes_ago: int | None = 15,
    base_changed_minutes_ago: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the real script against one PR state; CI Gate is green unless told."""
    write_pull_request(
        tmp_path / "bin",
        comments=comments,
        check_runs=[ci_gate(ci), kody_run("skipped"), *(check_runs or [])],
        reviews=reviews,
        labels=labels,
        gate=gate,
        pushed_minutes_ago=pushed_minutes_ago,
        base_changed_minutes_ago=base_changed_minutes_ago,
    )
    if failing_read:
        (tmp_path / "bin" / f"fail.{failing_read}").write_text("")
    return run_script(tmp_path)


def run_script(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), "999"],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "REVIEW_EVIDENCE_RETRY_PAUSE": "0",
        },
        timeout=60,
    )


class TestAReviewOfTheHead:
    def test_both_reviewers_read_the_head(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["codex-considered"],
        )
        assert result.returncode == 0, result.stdout
        assert "read by: codex, coderabbit" in result.stdout
        assert "CodeRabbit read this head" in result.stdout
        assert "Ready to merge" in result.stdout

    def test_a_codex_verdict_with_no_label_is_not_ready_whatever_the_gate_says(
        self, tmp_path: Path
    ) -> None:
        """A PR with no Python file: the gate is green until a workflow run sees the verdict."""
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            gate="success",
        )
        assert result.returncode == 1, result.stdout
        assert "Codex Review Gate: success" in result.stdout
        assert "not marked considered" in result.stdout
        assert "Ready to merge" not in result.stdout

    @pytest.mark.parametrize("reader", ["coderabbit", "kody"])
    def test_a_fallback_read_with_no_label_is_not_ready_whatever_the_gate_says(
        self, tmp_path: Path, reader: str
    ) -> None:
        """No Python file, no Codex verdict: the gate is green with nothing considered."""
        if reader == "coderabbit":
            comments, runs = [coderabbit_summary()], [coderabbit_run()]
        else:
            comments, runs = [kody_comment()], [coderabbit_run("skipped"), kody_run("success")]
        result = run_pre_merge(tmp_path, comments=comments, check_runs=runs, gate="success")
        assert result.returncode == 1, result.stdout
        assert f"read by: {reader}" in result.stdout
        assert "not marked considered" in result.stdout
        assert "Ready to merge" not in result.stdout

    def test_the_label_is_found_among_many(self, tmp_path: Path) -> None:
        """Every page of the labels is read, and the name matched whole."""
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["not-codex-considered", "codex-considered-later", "codex-considered"],
        )
        assert result.returncode == 0, result.stdout
        log = (tmp_path / "bin" / "gh.calls").read_text()
        assert "--paginate repos/linguistic76/skuel/issues/999/labels?per_page=100" in log

    def test_a_label_whose_name_only_contains_it_is_not_the_label(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["not-codex-considered", "codex-considered-later"],
        )
        assert result.returncode == 1, result.stdout
        assert "not marked considered" in result.stdout

    def test_a_codex_verdict_whose_label_cannot_be_read_is_not_ready(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["codex-considered"],
            failing_read="labels.json",
        )
        assert result.returncode == 1, result.stdout
        assert "labels could not be read" in result.stdout

    def test_coderabbit_alone_is_the_fallback(self, tmp_path: Path) -> None:
        """Codex gave no verdict; CodeRabbit read the head and the label is on."""
        result = run_pre_merge(
            tmp_path,
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["codex-considered"],
        )
        assert result.returncode == 0, result.stdout
        assert "read by: coderabbit" in result.stdout

    def test_green_gates_with_no_review_of_the_head_are_not_ready(self, tmp_path: Path) -> None:
        """A PR with no Python file passes the gate with no verdict: check 3 holds it."""
        result = run_pre_merge(tmp_path)
        assert result.returncode == 1, result.stdout
        assert "no reviewer has read this head" in result.stdout
        assert "Ready to merge" not in result.stdout

    def test_a_label_with_no_review_behind_it_is_not_ready(self, tmp_path: Path) -> None:
        result = run_pre_merge(tmp_path, labels=["codex-considered"])
        assert result.returncode == 1, result.stdout
        assert "no reviewer has read this head" in result.stdout

    def test_reviews_of_an_older_head_are_not_ready(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(OLDER_HEAD), coderabbit_summary(OLDER_HEAD)],
            check_runs=[coderabbit_run()],
        )
        assert result.returncode == 1, result.stdout
        assert "no reviewer has read this head" in result.stdout

    def test_a_summoned_kody_s_clean_run_is_a_review(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[kody_comment()],
            check_runs=[coderabbit_run("skipped"), kody_run("success")],
            labels=["codex-considered"],
        )
        assert result.returncode == 0, result.stdout
        assert "read by: kody" in result.stdout


class TestTheSecondReviewer:
    def test_a_review_still_running_is_waited_on(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary(OLDER_HEAD)],
            check_runs=[coderabbit_run(None, status="in_progress", started_minutes_ago=3)],
            labels=["codex-considered"],
        )
        assert result.returncode == 1, result.stdout
        assert "CodeRabbit is still reviewing this head" in result.stdout
        assert "read by: codex" in result.stdout

    def test_a_review_running_past_the_bound_is_not_waited_on(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict()],
            check_runs=[coderabbit_run(None, status="in_progress", started_minutes_ago=44)],
            labels=["codex-considered"],
            pushed_minutes_ago=45,
        )
        assert result.returncode == 0, result.stdout
        assert "still running 30 minutes on" in result.stdout

    def test_a_review_that_has_not_started_is_waited_on(self, tmp_path: Path) -> None:
        """Minutes after the push CodeRabbit has no check run yet: that is not a skip."""
        result = run_pre_merge(tmp_path, comments=[codex_verdict()], labels=["codex-considered"])
        assert result.returncode == 1, result.stdout
        assert "CodeRabbit has not started on this head" in result.stdout

    def test_a_review_that_never_started_is_not_waited_on_past_the_bound(
        self, tmp_path: Path
    ) -> None:
        result = run_pre_merge(
            tmp_path, comments=[codex_verdict()], labels=["codex-considered"], pushed_minutes_ago=45
        )
        assert result.returncode == 0, result.stdout
        assert "has not started 30 minutes on" in result.stdout

    def test_a_restarted_review_does_not_restart_the_wait(self, tmp_path: Path) -> None:
        """The wait is from the push, not from the latest attempt's start."""
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict()],
            check_runs=[
                coderabbit_run("neutral", started_minutes_ago=44),
                coderabbit_run(None, status="in_progress", started_minutes_ago=2),
            ],
            labels=["codex-considered"],
            pushed_minutes_ago=45,
        )
        assert result.returncode == 0, result.stdout
        assert "still running 30 minutes on" in result.stdout

    def test_the_wait_is_read_where_date_has_no_d_flag(self, tmp_path: Path) -> None:
        """BSD `date` refuses `-d`: a wait past its bound still reads as past it."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        bsd_date = bin_dir / "date"
        bsd_date.write_text(
            "#!/usr/bin/env bash\n"
            'for arg in "$@"; do [[ "$arg" == -d* ]] && { echo "date: illegal option -- d" >&2; exit 1; }; done\n'
            'exec /usr/bin/date "$@"\n'
        )
        bsd_date.chmod(0o755)
        result = run_pre_merge(
            tmp_path, comments=[codex_verdict()], labels=["codex-considered"], pushed_minutes_ago=45
        )
        assert result.returncode == 0, result.stdout
        assert "has not started 30 minutes on" in result.stdout

    def test_a_change_of_base_restarts_the_wait(self, tmp_path: Path) -> None:
        """Retargeted two minutes ago: the review of this diff has had two minutes.

        The review of the old diff, an hour back, is not this review's first attempt.
        """
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict()],
            check_runs=[
                coderabbit_run("success", started_minutes_ago=59, completed_minutes_ago=50),
                coderabbit_run(None, status="in_progress", started_minutes_ago=1),
            ],
            labels=["codex-considered"],
            pushed_minutes_ago=60,
            base_changed_minutes_ago=2,
        )
        assert result.returncode == 1, result.stdout
        assert "CodeRabbit is still reviewing this head" in result.stdout

    def test_a_head_nothing_is_on_record_for_is_waited_on(self, tmp_path: Path) -> None:
        """Seconds after a push: the log does not hold it and no check has started."""
        write_pull_request(
            tmp_path / "bin",
            comments=[codex_verdict()],
            check_runs=[
                check_run("github-actions", "success", name="CI Gate", started_minutes_ago=None),
                coderabbit_run(None, status="queued", started_minutes_ago=None),
            ],
            labels=["codex-considered"],
            pushed_minutes_ago=None,
        )
        result = run_script(tmp_path)
        assert result.returncode == 1, result.stdout
        assert "when the PR took this head is not on record yet" in result.stdout

    def test_a_push_never_on_record_does_not_hold_the_merge(self, tmp_path: Path) -> None:
        """The head's first check stands in for the push: the wait still ends."""
        write_pull_request(
            tmp_path / "bin",
            comments=[codex_verdict()],
            check_runs=[ci_gate(started_minutes_ago=45)],
            labels=["codex-considered"],
            pushed_minutes_ago=None,
        )
        result = run_script(tmp_path)
        assert result.returncode == 0, result.stdout
        assert "has not started 30 minutes on" in result.stdout

    @pytest.mark.parametrize("conclusion", ["neutral", "skipped"])
    def test_no_read_warns_and_does_not_block_what_codex_read(
        self, tmp_path: Path, conclusion: str
    ) -> None:
        """Rate limited (`neutral`) or paused (`skipped`): Codex's verdict carries the merge."""
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary(OLDER_HEAD)],
            check_runs=[coderabbit_run(conclusion)],
            labels=["codex-considered"],
        )
        assert result.returncode == 0, result.stdout
        assert "CodeRabbit has not read this head" in result.stdout
        assert f"check run {conclusion}" in result.stdout

    def test_a_running_review_with_nobody_else_is_two_failures(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            check_runs=[coderabbit_run(None, status="queued", started_minutes_ago=1)],
        )
        assert result.returncode == 1, result.stdout
        assert "no reviewer has read this head" in result.stdout
        assert "CodeRabbit is still reviewing this head" in result.stdout


class TestKody:
    def test_nothing_asks_for_kody(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["codex-considered"],
        )
        assert result.returncode == 0, result.stdout
        assert "Kody" not in result.stdout

    def test_changes_requested_still_blocks(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            reviews=[kody_review("CHANGES_REQUESTED")],
            labels=["codex-considered"],
        )
        assert result.returncode == 1, result.stdout
        assert "Kody has CHANGES_REQUESTED" in result.stdout
        # The head WAS read: check 3 is not the failing check.
        assert "no reviewer has read this head" not in result.stdout


def ready(
    tmp_path: Path, *, ci: str | None = "success", gate: str | None = "success"
) -> subprocess.CompletedProcess[str]:
    """A PR every check passes, but for the gate a test turns."""
    return run_pre_merge(
        tmp_path,
        comments=[codex_verdict(), coderabbit_summary()],
        check_runs=[coderabbit_run()],
        labels=["codex-considered"],
        ci=ci,
        gate=gate,
    )


class TestGatesAndReads:
    def test_the_control_is_ready(self, tmp_path: Path) -> None:
        result = ready(tmp_path)
        assert result.returncode == 0, result.stdout
        assert "CI Gate: success" in result.stdout
        assert "Codex Review Gate: success" in result.stdout

    @pytest.mark.parametrize(
        ("ci", "said"),
        [
            ("failure", "✗ CI Gate: failure"),
            (None, "CI Gate: still running"),
            ("cancelled", "✗ CI Gate: cancelled"),
        ],
    )
    def test_ci_gate_must_be_green(self, tmp_path: Path, ci: str | None, said: str) -> None:
        result = ready(tmp_path, ci=ci)
        assert result.returncode == 1, result.stdout
        assert said in result.stdout
        assert "Ready to merge" not in result.stdout

    @pytest.mark.parametrize(
        ("gate", "said"),
        [
            ("failure", "Codex Review Gate: failure but codex-considered is set"),
            ("pending", "⚠ Codex Review Gate: pending"),
            (None, "⚠ Codex Review Gate: pending"),
        ],
    )
    def test_the_review_gate_must_be_green(
        self, tmp_path: Path, gate: str | None, said: str
    ) -> None:
        result = ready(tmp_path, gate=gate)
        assert result.returncode == 1, result.stdout
        assert said in result.stdout
        assert "Ready to merge" not in result.stdout

    def test_a_pr_that_moved_while_it_was_checked_is_not_ready(self, tmp_path: Path) -> None:
        """Every check was of the head read at the start; the merge takes the PR as it is."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "pr.3.json").write_text(
            json.dumps({"head": {"sha": OLDER_HEAD}, "base": {"ref": "main"}})
        )
        result = ready(tmp_path)
        assert result.returncode == 1, result.stdout
        assert "moved, or could not be read again, while this ran" in result.stdout
        assert "Ready to merge" not in result.stdout

    def test_a_merge_base_that_moved_while_it_was_checked_is_not_ready(
        self, tmp_path: Path
    ) -> None:
        """The base grew into the PR's own history: the same head and base name, another diff."""
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "compare.read3.json").write_text(
            json.dumps({"merge_base_commit": {"sha": "d" * 40}})
        )
        result = ready(tmp_path)
        assert result.returncode == 1, result.stdout
        assert "moved, or could not be read again, while this ran" in result.stdout
        assert "Ready to merge" not in result.stdout

    def test_a_merge_base_that_cannot_be_read_is_exit_1(self, tmp_path: Path) -> None:
        result = run_pre_merge(tmp_path, failing_read="compare.json")
        assert result.returncode == 1
        assert "Could not read the merge base" in result.stderr

    def test_a_red_gate_under_a_set_label_says_the_label_may_be_stale(self, tmp_path: Path) -> None:
        result = run_pre_merge(
            tmp_path, comments=[codex_verdict()], labels=["codex-considered"], gate="failure"
        )
        assert result.returncode == 1, result.stdout
        assert "label may be stale" in result.stdout

    @pytest.mark.parametrize("file", ["comments.json", "reviews.json"])
    def test_a_failed_read_of_the_reviews_is_not_a_pass(self, tmp_path: Path, file: str) -> None:
        result = run_pre_merge(
            tmp_path,
            comments=[codex_verdict(), coderabbit_summary()],
            check_runs=[coderabbit_run()],
            labels=["codex-considered"],
            failing_read=file,
        )
        assert result.returncode == 1, result.stdout
        assert "could not read which reviewers have read this head" in result.stdout

    def test_a_pr_that_cannot_be_read_is_exit_1(self, tmp_path: Path) -> None:
        result = run_pre_merge(tmp_path, failing_read="pr.json")
        assert result.returncode == 1
        assert "Could not fetch PR #999" in result.stderr

    def test_usage(self, tmp_path: Path) -> None:
        result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 1
        assert "Usage: ./dev pre-merge <PR#>" in result.stderr
