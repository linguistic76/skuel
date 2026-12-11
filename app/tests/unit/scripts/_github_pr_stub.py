"""A stub ``gh`` that answers ``gh api`` reads of one pull request from JSON files.

The scripts under test pass ``--jq`` programs; the stub runs each program with
the real ``jq`` over the JSON the GitHub API would return, so the programs are
exercised too, not only the bash around them. Shapes follow the API responses
measured on PRs #1794 to #1799 (2026-12-09):

- CodeRabbit posts one issue comment by ``coderabbitai[bot]`` (a Bot), edited in
  place on each push, carrying the marker
  ``final_review_risk_coverage:{"sourceCommitId":…,"coveredCommitId":…,"kind":"reviewed"}``,
  and a check run by the app ``coderabbitai`` on the head, whose ``details_url``
  ends ``/pull/<number>`` or ``/pull/<number>?scope=…``. The comment is updated
  seconds before the run completes.
- The Codex review script posts a comment by a User whose first line is
  ``<!-- codex-cli-review head=<sha> base=<branch> merge-base=<sha> … -->``.
  The repository is public: a comment's ``author_association`` says whether its
  author is the owner, a member or a collaborator, or anyone else.
- Kody's check run (app ``kody-ai``) concludes ``skipped`` when it was not
  summoned and ``success`` when it ran clean; a clean run posts no review. It
  opens a comment on the PR it was summoned on seconds after the run starts and
  edits it when the run ends (#1794, #1797).
- A retarget or a force push of the base branch is a ``base_ref_changed`` /
  ``base_ref_force_pushed`` event among the PR's issue events (measured on
  #1322 to #1324).
- ``repos/<repo>/activity?ref=refs%2Fheads%2F<branch>`` lists the pushes to a
  branch newest first, each with ``timestamp``, ``before`` and ``after``
  (measured on #1800's branch and on ``main``). A comparison of a base branch
  and a head names the base's tip as ``base_commit``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypedDict

PR_NUMBER = 999
HEAD = "b572aa796aeb66a495d1948f4a9e492df02d9d32"
OLDER_HEAD = "76a00025ceca029c98fb609996858529df5e160c"
MERGE_BASE = "34bccf0881b82493d180015d7feb097efbb0401f"
BASE_TIP = "ac50110600000000000000000000000000000000"

GH_STUB = r"""#!/usr/bin/env bash
# Stub gh: `gh api <path> [--paginate] [--jq <program>]`, answered from the JSON
# files beside this script. `fail.<file>` makes that read answer an API error.
BIN=$(cd "$(dirname "$0")" && pwd)
printf '%s\n' "$*" >> "$BIN/gh.calls"
[[ "$1" == api ]] || { echo "gh stub: unexpected invocation: $*" >&2; exit 64; }
shift
jq_arg="." path=""
while (( $# )); do
  case "$1" in
    --jq) jq_arg=$2; shift 2 ;;
    --paginate) shift ;;
    *) path=$1; shift ;;
  esac
done
query=""
[[ "$path" == *\?* ]] && query=${path#*\?}
path=${path%%\?*}
case "$path" in
  repos/*/pulls/[0-9]*/reviews) file=reviews.json ;;
  repos/*/pulls/[0-9]*)
    # pr.<N>.json: what the Nth read of the PR answers, when a test moves it.
    reads=$(( $(cat "$BIN/pr_reads" 2>/dev/null || echo 0) + 1 ))
    echo "$reads" > "$BIN/pr_reads"
    file=pr.json
    [[ -f "$BIN/pr.$reads.json" ]] && file=pr.$reads.json ;;
  repos/*/issues/[0-9]*/comments) file=comments.json ;;
  repos/*/issues/[0-9]*/labels) file=labels.json ;;
  repos/*/issues/[0-9]*/events) file=events.json ;;
  repos/*/activity)
    # The head branch's pushes, or the base branch's.
    if [[ "$query" == *"refs%2Fheads%2F$(<"$BIN/head_ref")&"* ]]; then file=activity.head.json
    else file=activity.base.json; fi ;;
  repos/*/compare/*)
    # The base branch by name, or the base as it stood at one commit.
    left=${path##*/compare/}
    left=${left%%...*}
    file=compare.json
    if [[ -f "$BIN/compare.$left.json" ]]; then
      file=compare.$left.json
    else
      # compare.read<N>.json: what the Nth comparison by branch name answers,
      # when a test moves the merge base.
      reads=$(( $(cat "$BIN/compare_reads" 2>/dev/null || echo 0) + 1 ))
      echo "$reads" > "$BIN/compare_reads"
      [[ -f "$BIN/compare.read$reads.json" ]] && file=compare.read$reads.json
    fi ;;
  repos/*/commits/*/check-runs) file=check_runs.json ;;
  repos/*/commits/*/statuses) file=statuses.json ;;
  *) echo "gh stub: unexpected path: $path" >&2; exit 64 ;;
esac
if [[ -f "$BIN/fail.$file" ]]; then
  echo "HTTP 502: Bad Gateway (https://api.github.com/$path)" >&2
  exit 1
fi
jq -r "$jq_arg" "$BIN/$file"
"""


class Comment(TypedDict):
    user: dict[str, str]
    author_association: str
    created_at: str
    updated_at: str
    body: str


class CheckRun(TypedDict):
    id: int
    details_url: str
    name: str
    app: dict[str, str]
    status: str
    conclusion: str | None
    started_at: str | None
    completed_at: str | None


class BasePush(TypedDict):
    """A push to the base branch, and the merge base the PR had before it."""

    minutes_ago: int
    merge_base_before: str
    created_the_branch: bool


class Review(TypedDict):
    user: dict[str, str]
    state: str
    commit_id: str
    submitted_at: str


def user_comment(body: str, login: str = "someone", association: str = "OWNER") -> Comment:
    return {
        "user": {"login": login, "type": "User"},
        "author_association": association,
        "created_at": minutes_ago(5),
        "updated_at": minutes_ago(5),
        "body": body,
    }


def bot_comment(
    body: str, login: str, *, created_minutes_ago: int = 5, updated_minutes_ago: int = 2
) -> Comment:
    return {
        "user": {"login": login, "type": "Bot"},
        "author_association": "NONE",
        "created_at": minutes_ago(created_minutes_ago),
        "updated_at": minutes_ago(min(created_minutes_ago, updated_minutes_ago)),
        "body": body,
    }


def codex_verdict_body(
    head: str = HEAD, base: str = "main", verdict: str = "clean", merge_base: str = MERGE_BASE
) -> str:
    return (
        f"<!-- codex-cli-review head={head} base={base} merge-base={merge_base}"
        f" model=gpt-6.2-astra effort=high verdict={verdict} findings=0 digest=0123456789abcdef -->\n"
        "**Codex review:** clean\n"
    )


def codex_verdict(
    head: str = HEAD,
    base: str = "main",
    *,
    merge_base: str = MERGE_BASE,
    association: str = "OWNER",
) -> Comment:
    return user_comment(
        codex_verdict_body(head, base, merge_base=merge_base), association=association
    )


def kody_comment(*, created_minutes_ago: int = 9) -> Comment:
    """The comment Kody opens when a run starts (a check run starts 10 minutes ago)."""
    return bot_comment(
        "# Kody Review Complete", "kody-ai[bot]", created_minutes_ago=created_minutes_ago
    )


def coderabbit_summary_body(covered: str = HEAD, kind: str = "reviewed") -> str:
    coverage = json.dumps(
        {"sourceCommitId": covered, "coveredCommitId": covered, "kind": kind},
        separators=(",", ":"),
    )
    return (
        "<!-- coderabbit-ai-generated:v1 -->\n\n"
        "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->\n"
        "<!-- recent_review_status_start -->\n\n"
        "No actionable comments were generated in the recent review.\n\n"
        "<!-- recent_review_status_end -->\n"
        "<!-- final_review_risk_start -->\n"
        "<!-- final_review_risk_label\n"
        f"**Merge Risk:** **⚪ Minimal** · up to `{covered[:5]}`\n"
        "-->\n"
        f"<!-- final_review_risk_coverage:{coverage} -->\n"
        "<!-- final_review_risk_end -->\n"
    )


def coderabbit_summary(
    covered: str = HEAD, kind: str = "reviewed", *, updated_minutes_ago: int = 2
) -> Comment:
    """The one summary comment, opened with the PR and edited as each review ends."""
    return bot_comment(
        coderabbit_summary_body(covered, kind),
        "coderabbitai[bot]",
        created_minutes_ago=600,
        updated_minutes_ago=updated_minutes_ago,
    )


def minutes_ago(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_run(
    slug: str,
    conclusion: str | None,
    *,
    status: str = "completed",
    name: str | None = None,
    started_minutes_ago: int | None = 10,
    completed_minutes_ago: int = 1,
    pr: int = PR_NUMBER,
) -> CheckRun:
    """A check run. ``write_pull_request`` numbers a PR's runs in list order."""
    names = {"coderabbitai": "CodeRabbit", "kody-ai": "Kody Code Review"}
    links = {
        "coderabbitai": f"https://app.coderabbit.ai/change-stack/o/r/pull/{pr}?scope=ghh_x",
        "kody-ai": "https://kodus.io",
    }
    return {
        "id": 148_000_000_000,
        "details_url": links.get(slug, "https://github.com/o/r/actions/runs/1/job/2"),
        "name": name or names.get(slug, slug),
        "app": {"slug": slug},
        "status": status,
        "conclusion": conclusion,
        "started_at": None if started_minutes_ago is None else minutes_ago(started_minutes_ago),
        "completed_at": minutes_ago(completed_minutes_ago) if status == "completed" else None,
    }


def coderabbit_run(
    conclusion: str | None = "success",
    *,
    status: str = "completed",
    started_minutes_ago: int | None = 10,
    completed_minutes_ago: int = 1,
    pr: int = PR_NUMBER,
) -> CheckRun:
    return check_run(
        "coderabbitai",
        conclusion,
        status=status,
        started_minutes_ago=started_minutes_ago,
        completed_minutes_ago=completed_minutes_ago,
        pr=pr,
    )


def kody_run(
    conclusion: str | None = "skipped",
    *,
    status: str = "completed",
    started_minutes_ago: int | None = 10,
    completed_minutes_ago: int = 1,
) -> CheckRun:
    return check_run(
        "kody-ai",
        conclusion,
        status=status,
        started_minutes_ago=started_minutes_ago,
        completed_minutes_ago=completed_minutes_ago,
    )


def ci_gate(conclusion: str | None = "success", *, started_minutes_ago: int = 10) -> CheckRun:
    return check_run(
        "github-actions", conclusion, name="CI Gate", started_minutes_ago=started_minutes_ago
    )


def base_push(
    minutes_ago: int, *, merge_base_before: str = MERGE_BASE, created_the_branch: bool = False
) -> BasePush:
    """A push to the base branch; by default one that left the merge base alone."""
    return {
        "minutes_ago": minutes_ago,
        "merge_base_before": merge_base_before,
        "created_the_branch": created_the_branch,
    }


def base_before(n: int) -> str:
    """The commit the base stood at before its ``n``th push, newest first."""
    return f"{n + 1:040x}"


def kody_review(state: str, commit_id: str = HEAD, *, submitted_minutes_ago: int = 2) -> Review:
    return {
        "user": {"login": "kody-ai[bot]"},
        "state": state,
        "commit_id": commit_id,
        "submitted_at": minutes_ago(submitted_minutes_ago),
    }


HEAD_REF = "feature"


def write_pull_request(
    bin_dir: Path,
    *,
    head: str = HEAD,
    base: str = "main",
    comments: list[Comment] | None = None,
    check_runs: list[CheckRun] | None = None,
    reviews: list[Review] | None = None,
    labels: list[str] | None = None,
    gate: str | None = "success",
    merge_base: str = MERGE_BASE,
    base_changed_minutes_ago: int | None = None,
    opened_minutes_ago: int = 600,
    pushed_minutes_ago: int | None = 15,
    base_pushes: list[BasePush] | None = None,
    head_repo: str = "linguistic76/skuel",
    head_branch_moved_on_minutes_ago: int | None = None,
) -> None:
    """Install the stub and describe one PR: what each read of it answers.

    ``check_runs`` is in creation order: GitHub's ids rise the same way.
    ``pushed_minutes_ago`` is when the head branch took ``head`` (``None``: the
    activity log does not hold that push). ``base_pushes`` is newest first.
    ``head_branch_moved_on_minutes_ago``: the log's newest entry is a later
    push, to another commit.
    """
    runs = [{**run, "id": 148_000_000_000 + n} for n, run in enumerate(check_runs or [])]
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(0o755)
    (bin_dir / "head_ref").write_text(HEAD_REF)
    statuses = [] if gate is None else [{"context": "Codex Review Gate", "state": gate}]
    head_pushes = [
        {"timestamp": minutes_ago(900), "before": "0" * 40, "after": OLDER_HEAD},
    ]
    if pushed_minutes_ago is not None:
        head_pushes.insert(
            0, {"timestamp": minutes_ago(pushed_minutes_ago), "before": OLDER_HEAD, "after": head}
        )
    if head_branch_moved_on_minutes_ago is not None:
        moved_on = {
            "timestamp": minutes_ago(head_branch_moved_on_minutes_ago),
            "before": head,
            "after": "9" * 40,
        }
        head_pushes.insert(0, moved_on)
    files: dict[str, object] = {
        "pr.json": {
            "head": {"sha": head, "ref": HEAD_REF, "repo": {"full_name": head_repo}},
            "base": {"ref": base},
            "created_at": minutes_ago(opened_minutes_ago),
        },
        "comments.json": comments or [],
        "check_runs.json": {"check_runs": runs},
        "reviews.json": reviews or [],
        "labels.json": [{"name": name} for name in labels or []],
        "statuses.json": statuses,
        "compare.json": {
            "merge_base_commit": {"sha": merge_base},
            "base_commit": {"sha": BASE_TIP},
        },
        "activity.head.json": head_pushes,
        # The log reaches the base's tip: its newest entry ends there.
        "activity.base.json": [
            {
                "timestamp": minutes_ago(push["minutes_ago"]),
                "before": "0" * 40 if push["created_the_branch"] else base_before(n),
                "after": BASE_TIP if n == 0 else base_before(n - 1),
            }
            for n, push in enumerate(base_pushes or [])
        ]
        or [{"timestamp": minutes_ago(900), "before": "f" * 40, "after": BASE_TIP}],
        "events.json": [
            {"event": "committed"},
            {"event": "labeled", "created_at": minutes_ago(1)},
        ]
        + (
            []
            if base_changed_minutes_ago is None
            else [
                {
                    "event": "base_ref_force_pushed",
                    "created_at": minutes_ago(base_changed_minutes_ago),
                }
            ]
        ),
    }
    for n, push in enumerate(base_pushes or []):
        files[f"compare.{base_before(n)}.json"] = {
            "merge_base_commit": {"sha": push["merge_base_before"]}
        }
    for name, value in files.items():
        (bin_dir / name).write_text(json.dumps(value))
