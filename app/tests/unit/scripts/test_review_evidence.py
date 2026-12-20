"""Tests for scripts/review_evidence.sh — which reviewers have read a PR's head.

The label applier and ``./dev pre-merge`` both stand on this script's answer,
so what it holds is what a label and a merge stand on:

1. A review counts only for the head the PR has now: a Codex verdict for
   another head or base, and a CodeRabbit summary covering an older head, are
   ``none``.
2. Who wrote it counts: a Codex verdict is a User's comment whose FIRST line is
   the marker; CodeRabbit's change-assessment marker counts only in a comment by
   its own bot account. A comment that quotes either is not a review.
3. CodeRabbit's check alone is no read, and neither is its comment alone: a
   skipped review ends the check, a rate-limited one ends it ``neutral``, and
   the comment keeps the last head it covered.
4. A review is of one diff. A bot's run counts when it started since the PR
   had the diff it has now: since it took this head, was last retargeted, and
   a push to its base last moved the merge base.
5. A read that failed is exit 1, never "no review".

Approach: the stub ``gh`` in ``_github_pr_stub`` answers each read from JSON in
the API's shape and runs the script's own ``--jq`` programs on it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.unit.scripts._github_pr_stub import (
    HEAD,
    MERGE_BASE,
    OLDER_HEAD,
    base_before,
    base_push,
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


def stamp(tmp_path: Path, file: str, key: str, row: int | None = 0) -> str:
    """A timestamp the stub answers: the one the script should print back."""
    data = json.loads((tmp_path / "bin" / file).read_text())
    return str((data if row is None else data[row])[key])


def restamp_run(tmp_path: Path, started_at: str) -> None:
    """Give the PR's one check run a start read from another answer: the same second."""
    file = tmp_path / "bin" / "check_runs.json"
    data = json.loads(file.read_text())
    (run,) = data["check_runs"]
    run["started_at"] = started_at
    file.write_text(json.dumps(data))


def calls(tmp_path: Path) -> str:
    return (tmp_path / "bin" / "gh.calls").read_text()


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


# A passed check with no summary naming the head as the commit CodeRabbit assessed.
NO_MARKER = ("none", "check run success; no change_assessment_commit marker on the PR")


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
        assert rows["coderabbit"] == NO_MARKER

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

    def test_a_check_of_another_name_by_the_app_is_not_the_review(self, tmp_path: Path) -> None:
        # The review was rate limited; a later check of the app's passed.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[
                coderabbit_run("neutral"),
                check_run("coderabbitai", "success", name="CodeRabbit Tools", pr=999),
            ],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"] == (
            "none",
            f"check run neutral; summary comment covers {HEAD[:8]}",
        )

    def test_a_reply_by_the_bot_quoting_coverage_is_not_its_summary(self, tmp_path: Path) -> None:
        reply = bot_comment(
            "As noted:\n" + coderabbit_summary_body().split("\n", 3)[3], "coderabbitai[bot]"
        )
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary(OLDER_HEAD), reply],
            check_runs=[coderabbit_run()],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"
        assert OLDER_HEAD[:8] in rows["coderabbit"][1]

    def test_a_later_comment_by_the_bot_quoting_its_whole_summary_is_not_the_summary(
        self, tmp_path: Path
    ) -> None:
        # It keeps one summary, the first it wrote, and edits it.
        quoted = bot_comment(coderabbit_summary_body(), "coderabbitai[bot]", created_minutes_ago=5)
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary(OLDER_HEAD), quoted],
            check_runs=[coderabbit_run()],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "none"
        assert OLDER_HEAD[:8] in rows["coderabbit"][1]


class TestSinceWhenThePrHasHadThisDiff:
    """A bot's review is of the diff the PR had when its run started."""

    def test_the_wait_on_a_running_review_is_from_the_push(self, tmp_path: Path) -> None:
        # A retry does not restart the wait, and the first attempt did not start it.
        write_pull_request(
            tmp_path / "bin",
            check_runs=[
                coderabbit_run("neutral", started_minutes_ago=39),
                coderabbit_run(None, status="in_progress", started_minutes_ago=2),
            ],
            pushed_minutes_ago=40,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("running", stamp(tmp_path, "activity.head.json", "timestamp"))

    @pytest.mark.parametrize("status", ["queued", None], ids=["queued", "no-run"])
    def test_the_wait_on_a_review_not_yet_started_is_from_the_push(
        self, tmp_path: Path, status: str | None
    ) -> None:
        runs = [coderabbit_run(None, status=status, started_minutes_ago=None)] if status else []
        write_pull_request(tmp_path / "bin", check_runs=runs, pushed_minutes_ago=3)
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == (
            "running" if status else "pending",
            stamp(tmp_path, "activity.head.json", "timestamp"),
        )

    def test_checks_another_branch_ran_on_the_commit_do_not_start_the_wait(
        self, tmp_path: Path
    ) -> None:
        # Another branch had this commit checked an hour ago; this PR's branch
        # took it three minutes ago.
        write_pull_request(
            tmp_path / "bin",
            check_runs=[
                ci_gate(started_minutes_ago=60),
                coderabbit_run("success", started_minutes_ago=59, pr=1000),
            ],
            pushed_minutes_ago=3,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", stamp(tmp_path, "activity.head.json", "timestamp"))

    def test_a_pr_opened_after_the_push_took_the_head_when_it_opened(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", pushed_minutes_ago=3000, opened_minutes_ago=20)
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", stamp(tmp_path, "pr.json", "created_at", None))

    def test_a_push_the_log_does_not_hold_starts_no_wait(self, tmp_path: Path) -> None:
        # Not the PR's opening, hours ago: when the PR took the head is unknown.
        write_pull_request(tmp_path / "bin", pushed_minutes_ago=None)
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", "")

    def test_an_earlier_visit_to_the_same_head_does_not_start_the_wait(
        self, tmp_path: Path
    ) -> None:
        # The branch held this head an hour ago and has moved on since; the
        # log does not yet hold the push that brought it back.
        write_pull_request(
            tmp_path / "bin", pushed_minutes_ago=60, head_branch_moved_on_minutes_ago=1
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", "")

    def test_the_head_s_first_check_stands_in_for_a_push_the_log_does_not_hold(
        self, tmp_path: Path
    ) -> None:
        # The wait is bounded all the same: something started on the head.
        first = ci_gate(started_minutes_ago=12)
        write_pull_request(
            tmp_path / "bin",
            check_runs=[first, ci_gate(started_minutes_ago=3)],
            pushed_minutes_ago=None,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", first["started_at"])

    def test_a_check_from_before_the_pr_opened_does_not_stand_in(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            check_runs=[ci_gate(started_minutes_ago=3000)],
            pushed_minutes_ago=None,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"] == ("pending", "")

    def test_a_run_started_in_the_second_the_pr_opened_is_of_this_diff(
        self, tmp_path: Path
    ) -> None:
        # Stamps are whole seconds.
        run = coderabbit_run()
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[run],
            pushed_minutes_ago=3000,
        )
        restamp_run(tmp_path, stamp(tmp_path, "pr.json", "created_at", None))
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"

    def test_a_run_started_in_the_second_the_base_changed_is_not(self, tmp_path: Path) -> None:
        # It could have started either side of the change.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run()],
            base_changed_minutes_ago=5,
        )
        restamp_run(tmp_path, stamp(tmp_path, "events.json", "created_at", 2))
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "pending"

    @pytest.mark.parametrize("moved", [True, False], ids=["moved-it", "left-it"])
    def test_a_base_push_in_the_second_the_pr_took_the_head_is_looked_at(
        self, tmp_path: Path, moved: bool
    ) -> None:
        # Head push, base push and the review's start in one second: the run
        # could have started either side of the base push, so one that moved
        # the merge base leaves the run out, and one that did not changes nothing.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run()],
            base_pushes=[base_push(10, merge_base_before="d" * 40 if moved else MERGE_BASE)],
            pushed_minutes_ago=10,
        )
        took = stamp(tmp_path, "activity.head.json", "timestamp")
        log = tmp_path / "bin" / "activity.base.json"
        pushes = json.loads(log.read_text())
        pushes[0]["timestamp"] = took
        log.write_text(json.dumps(pushes))
        restamp_run(tmp_path, took)
        code, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"][0] == ("pending" if moved else "read")
        assert code == (5 if moved else 0)

    def test_a_log_that_does_not_reach_the_base_s_tip_is_a_failed_read(
        self, tmp_path: Path
    ) -> None:
        # The comparison saw a push the log does not hold yet: whether it
        # moved the merge base cannot be told, so nothing is answered.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run()],
            base_pushes=[base_push(20)],
        )
        log = tmp_path / "bin" / "activity.base.json"
        rows = json.loads(log.read_text())
        rows[0]["after"] = "8" * 40
        log.write_text(json.dumps(rows))
        code, answered, stderr = evidence(tmp_path)
        assert code == 1
        assert answered == {}
        assert "does not reach its tip" in stderr

    def test_a_review_of_a_head_whose_push_the_log_does_not_hold_still_counts(
        self, tmp_path: Path
    ) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run()],
            pushed_minutes_ago=None,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"

    def test_a_fork_s_pushes_are_read_from_the_fork(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", head_repo="someone/skuel", pushed_minutes_ago=3)
        _, rows, _ = evidence(tmp_path)
        assert "repos/someone/skuel/activity?ref=refs%2Fheads%2Ffeature&" in calls(tmp_path)
        assert rows["coderabbit"] == ("pending", stamp(tmp_path, "activity.head.json", "timestamp"))

    @pytest.mark.parametrize(
        ("started", "completed"), [(14, 12), (10, 2)], ids=["ended-before", "ended-after"]
    )
    def test_a_review_that_started_before_the_base_changed_is_of_another_diff(
        self, tmp_path: Path, started: int, completed: int
    ) -> None:
        # Its marker names no base: a retarget or a rewritten base is another
        # diff, and the wait on a review of this one starts there.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[
                coderabbit_run(started_minutes_ago=started, completed_minutes_ago=completed)
            ],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"] == ("pending", stamp(tmp_path, "events.json", "created_at", 2))

    def test_a_review_that_started_after_the_base_changed_is_a_read(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=4, completed_minutes_ago=2)],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"

    def test_a_base_that_grew_into_the_pr_s_history_is_another_diff(self, tmp_path: Path) -> None:
        # The base fast-forwarded to a commit the PR already had: no event, a
        # new merge base, and a smaller diff than the one that was reviewed.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=10)],
            base_pushes=[base_push(5, merge_base_before="d" * 40)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"] == ("pending", stamp(tmp_path, "activity.base.json", "timestamp"))

    def test_a_review_since_the_base_grew_into_the_pr_s_history_is_a_read(
        self, tmp_path: Path
    ) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=4)],
            base_pushes=[base_push(5, merge_base_before="d" * 40)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"

    def test_base_pushes_that_left_the_merge_base_alone_change_nothing(
        self, tmp_path: Path
    ) -> None:
        # Other PRs merged: one comparison, from the base as it stood before
        # the oldest of them, settles it.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=10)],
            base_pushes=[base_push(2), base_push(4), base_push(6)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"
        compared = [line for line in calls(tmp_path).splitlines() if "/compare/0" in line]
        assert len(compared) == 1
        assert f"/compare/{base_before(2)}...{HEAD}" in compared[0]

    @pytest.mark.parametrize("started", [5, 7], ids=["after-it", "before-it"])
    def test_the_latest_base_push_that_moved_the_merge_base_is_found(
        self, tmp_path: Path, started: int
    ) -> None:
        # Three pushes since the head. The middle one moved the merge base to
        # where it is; an earlier one moved it too, and a later merge to the
        # base changed nothing. A review counts from the middle one on.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=started)],
            base_pushes=[
                base_push(2),
                base_push(6, merge_base_before="d" * 40),
                base_push(9, merge_base_before="e" * 40),
            ],
        )
        code, rows, _ = evidence(tmp_path)
        if started == 5:
            assert code == 0
            assert rows["coderabbit"][0] == "read"
        else:
            assert code == 5
            assert rows["coderabbit"] == (
                "pending",
                stamp(tmp_path, "activity.base.json", "timestamp", 1),
            )

    def test_a_base_push_from_before_the_pr_took_the_head_is_not_looked_at(
        self, tmp_path: Path
    ) -> None:
        # The head was pushed since: whatever reviewed it saw the base as it is.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=10)],
            base_pushes=[base_push(20, merge_base_before="d" * 40)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["coderabbit"][0] == "read"
        assert "/compare/0" not in calls(tmp_path)

    def test_a_base_branch_created_since_is_another_diff(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=10)],
            base_pushes=[base_push(5, created_the_branch=True)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"][0] == "pending"

    def test_a_full_page_of_base_pushes_hides_what_came_before(self, tmp_path: Path) -> None:
        # A hundred pushes since the head, none moving the merge base: an older
        # one out of sight may have. The diff is known only since the oldest seen.
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[coderabbit_run(started_minutes_ago=199)],
            base_pushes=[base_push(n + 1) for n in range(100)],
            pushed_minutes_ago=200,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["coderabbit"] == (
            "pending",
            stamp(tmp_path, "activity.base.json", "timestamp", 99),
        )

    def test_a_codex_verdict_names_its_diff_and_needs_no_clock(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[codex_verdict(merge_base=MERGE_BASE)],
            base_pushes=[base_push(1, merge_base_before="d" * 40)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["codex"][0] == "read"


class TestCodeRabbitRuns:
    def test_the_latest_check_run_on_the_head_decides(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[coderabbit_summary()],
            check_runs=[
                coderabbit_run("success", started_minutes_ago=20),
                coderabbit_run(None, status="in_progress", started_minutes_ago=1),
            ],
            pushed_minutes_ago=30,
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
            pushed_minutes_ago=30,
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["coderabbit"][0] == "running"

    @pytest.mark.parametrize(
        "body",
        [
            # The coverage record CodeRabbit wrote before its change assessment.
            "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
            '<!-- final_review_risk_coverage:{"sourceCommitId":"' + HEAD + '",'
            '"coveredCommitId":"' + HEAD + '","kind":"reviewed"} -->\n',
            # A skipped review's summary: the notice, and no assessment.
            "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
            "<!-- This is an auto-generated comment: skip review by coderabbit.ai -->\n"
            "<!-- end of auto-generated comment: skip review by coderabbit.ai -->\n",
        ],
        ids=["coverage-record", "skip-notice"],
    )
    def test_a_summary_with_no_change_assessment_is_not_a_read(
        self, tmp_path: Path, body: str
    ) -> None:
        write_pull_request(
            tmp_path / "bin",
            comments=[bot_comment(body, "coderabbitai[bot]", created_minutes_ago=600)],
            check_runs=[coderabbit_run()],
        )
        code, rows, stderr = evidence(tmp_path)
        assert code == 5, stderr
        assert rows["coderabbit"] == NO_MARKER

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
            '<!-- change_assessment_commit:"not-a-sha" -->',
            '<!-- change_assessment_commit:"' + HEAD[:12] + '" -->',
            "<!-- change_assessment_commit:" + HEAD + " -->",
            '<!-- change_assessment_commit:["' + HEAD + '"] -->',
        ],
        ids=["not-a-sha", "short-sha", "unquoted", "in-a-list"],
    )
    def test_a_marker_in_another_shape_is_none_not_an_error(
        self, tmp_path: Path, marker: str
    ) -> None:
        # The summary itself, with only its change assessment in another shape.
        body, replaced = re.subn(
            r"<!-- change_assessment_commit:.* -->", lambda _: marker, coderabbit_summary_body()
        )
        assert replaced == 1
        write_pull_request(
            tmp_path / "bin",
            comments=[bot_comment(body, "coderabbitai[bot]", created_minutes_ago=600)],
            check_runs=[coderabbit_run()],
        )
        code, rows, stderr = evidence(tmp_path)
        assert code == 5, stderr
        assert rows["coderabbit"] == NO_MARKER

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

    def test_a_review_by_a_run_that_started_before_the_base_changed_is_not(
        self, tmp_path: Path
    ) -> None:
        # It was reviewing the old diff when the base moved under it.
        write_pull_request(
            tmp_path / "bin",
            reviews=[kody_review("COMMENTED", submitted_minutes_ago=2)],
            check_runs=[kody_run("success", started_minutes_ago=10)],
            base_changed_minutes_ago=5,
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 5
        assert rows["kody"][0] == "none"

    def test_a_later_run_for_another_pr_on_the_head_does_not_undo_a_clean_run_here(
        self, tmp_path: Path
    ) -> None:
        # Two PRs share the head: opening the second adds a `skipped` run to
        # the commit. The clean run Kody commented on here is still this PR's.
        write_pull_request(
            tmp_path / "bin",
            comments=[kody_comment()],
            check_runs=[kody_run("success"), kody_run("skipped", started_minutes_ago=1)],
        )
        code, rows, _ = evidence(tmp_path)
        assert code == 0
        assert rows["kody"][0] == "read"

    def test_a_run_under_way_is_running(self, tmp_path: Path) -> None:
        write_pull_request(
            tmp_path / "bin",
            check_runs=[kody_run(None, status="in_progress", started_minutes_ago=1)],
        )
        _, rows, _ = evidence(tmp_path)
        assert rows["kody"] == ("running", stamp(tmp_path, "activity.head.json", "timestamp"))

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
        assert f"commits/{HEAD}/check-runs?filter=all&per_page=100" in calls(tmp_path)

    def test_the_check_runs_are_read_before_the_comments(self, tmp_path: Path) -> None:
        # A reviewer edits its comment, then ends its run: a run read as ended
        # has its comment written by the time the comments are read.
        write_pull_request(tmp_path / "bin")
        evidence(tmp_path)
        log = calls(tmp_path)
        assert log.index("/check-runs?") < log.index("/issues/999/comments?")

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
            "activity.head.json",
            "activity.base.json",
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

    def test_a_failed_read_of_the_base_as_it_stood_is_exit_1(self, tmp_path: Path) -> None:
        write_pull_request(tmp_path / "bin", comments=[codex_verdict()], base_pushes=[base_push(5)])
        (tmp_path / "bin" / f"fail.compare.{base_before(0)}.json").write_text("")
        code, rows, stderr = evidence(tmp_path)
        assert code == 1
        assert rows == {}
        assert "as it stood" in stderr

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
