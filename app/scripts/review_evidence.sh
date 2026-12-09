#!/usr/bin/env bash
# Which reviewers have read a PR's head.
#
# The `codex-considered` label and a merge both stand on a review of the head
# the PR has now. This script reads the PR and reports, for each reviewer,
# whether its review of that head is on it. It reads; it writes nothing.
#
#   codex       The verdict comment request_codex_review.sh posts: a comment by
#               a User whose first line is
#               `<!-- codex-cli-review head=<head> base=<base> …`.
#   coderabbit  Both of: its summary comment (by `coderabbitai[bot]`, a Bot,
#               edited in place on each push) names the head as covered — the
#               marker `final_review_risk_coverage:{…,"coveredCommitId":"<head>",
#               "kind":"reviewed"}` — and its check run on the head concluded
#               `success`. Neither alone is a read: a skipped review also ends
#               the check, a rate-limited or failed one ends it `neutral`, and
#               the comment keeps the last head it covered. CodeRabbit documents
#               no marker, so this one is read strictly: a comment in any other
#               shape is `none`, never a guess.
#   kody        Reviews only when summoned. A review object by `kody-ai[bot]`
#               on the head, or its check run on the head concluding `success`
#               (a clean Kody run posts no review object).
#
# Usage:
#   scripts/review_evidence.sh <pr-number> <head-sha> <base-branch>
#
# Output: one line per reviewer, tab-separated — <reviewer> <state> <detail>.
#   read      its review of this head is on the PR
#   running   its check run on this head has not concluded (detail: started_at)
#   blocking  kody only: its latest review is CHANGES_REQUESTED
#   none      no review of this head (detail: what was found instead)
#
# Exit codes: 0 at least one reviewer is `read` | 5 none is
#             1 usage, or the PR could not be read (a failed read is not `none`)

set -uo pipefail

REPO="linguistic76/skuel"
PR="${1:-}"
HEAD_SHA="${2:-}"
BASE="${3:-}"

if [[ $# -ne 3 || ! "$PR" =~ ^[0-9]+$ || ! "$HEAD_SHA" =~ ^[0-9a-f]{40}$ || ! "$BASE" =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "usage: $0 <pr-number> <head-sha (40 hex)> <base-branch>" >&2
  exit 1
fi

# stdout is the answer and stderr only diagnosis (gh writes notices there).
gh_read() {
  local out errf
  errf=$(mktemp) || return 1
  for attempt in 1 2 3; do
    if out=$(gh "$@" 2>"$errf"); then
      rm -f "$errf"
      printf '%s\n' "$out"
      return 0
    fi
    (( attempt < 3 )) && sleep "${REVIEW_EVIDENCE_RETRY_PAUSE:-2}"
  done
  cat "$errf" >&2
  rm -f "$errf"
  return 1
}

WORK=$(mktemp -d) || exit 1
trap 'rm -rf "$WORK"' EXIT

# Each read lands in a file as a stream of one-line JSON objects (comment
# bodies are too large to pass as arguments); an empty stream is no rows.
gh_read api --paginate "repos/$REPO/issues/$PR/comments?per_page=100" \
  --jq '.[] | {login: .user.login, type: .user.type, body: .body} | tojson' > "$WORK/comments" \
  || { echo "✗ could not read PR #$PR's comments" >&2; exit 1; }
gh_read api --paginate "repos/$REPO/commits/$HEAD_SHA/check-runs?per_page=100" \
  --jq '.check_runs[] | {slug: .app.slug, status: .status, conclusion: .conclusion, started_at: .started_at} | tojson' > "$WORK/runs" \
  || { echo "✗ could not read the check runs on ${HEAD_SHA:0:8}" >&2; exit 1; }
gh_read api --paginate "repos/$REPO/pulls/$PR/reviews?per_page=100" \
  --jq '.[] | {login: .user.login, state: .state, commit_id: .commit_id} | tojson' > "$WORK/reviews" \
  || { echo "✗ could not read PR #$PR's reviews" >&2; exit 1; }

REPORT=$(jq -r -n \
  --arg head "$HEAD_SHA" \
  --arg verdict "<!-- codex-cli-review head=$HEAD_SHA base=$BASE " \
  --slurpfile comments "$WORK/comments" \
  --slurpfile runs "$WORK/runs" \
  --slurpfile reviews "$WORK/reviews" '
  def short: .[0:8];
  def last_run($slug): [$runs[] | select(.slug == $slug)] | sort_by(.started_at // "") | last;

  def codex_row:
    if ([$comments[] | select(.type == "User" and (.body | startswith($verdict)))] | length) > 0
    then ["codex", "read", "verdict comment for \($head | short)"]
    else ["codex", "none", "no verdict comment for \($head | short) against this base"] end;

  def coderabbit_row:
    [$comments[] | select(.login == "coderabbitai[bot]" and .type == "Bot") | .body
     | match("final_review_risk_coverage:(\\{[^{}]*\\})"; "g").captures[0].string
     | (try fromjson catch empty)
     | select(type == "object" and .kind == "reviewed") | .coveredCommitId
     | select(type == "string")] as $covered
    | last_run("coderabbitai") as $run
    | if $run != null and $run.status != "completed" then
        ["coderabbit", "running", ($run.started_at // "")]
      elif ($covered | index($head)) != null and $run != null and $run.conclusion == "success" then
        ["coderabbit", "read", "summary comment covers \($head | short); check run success"]
      else
        ["coderabbit", "none",
         (if $run == null then "no check run on \($head | short)"
          else "check run \($run.conclusion // "unconcluded")" end)
         + "; "
         + (if ($covered | length) == 0 then "no coverage marker on the PR"
            elif ($covered | index($head)) != null then "summary comment covers \($head | short)"
            else "summary comment covers \($covered | last | short), not \($head | short)" end)]
      end;

  def kody_row:
    [$reviews[] | select(.login == "kody-ai[bot]")] as $kody
    | [$kody[] | select(.commit_id == $head)] as $here
    | last_run("kody-ai") as $run
    | if ($kody | length) > 0 and ($kody | last | .state) == "CHANGES_REQUESTED" then
        ["kody", "blocking", "latest review is CHANGES_REQUESTED"]
      elif ($here | length) > 0 then
        ["kody", "read", "review \($here | last | .state) on \($head | short)"]
      elif $run != null and $run.status != "completed" then
        ["kody", "running", ($run.started_at // "")]
      elif $run != null and $run.conclusion == "success" then
        ["kody", "read", "check run success on \($head | short) (a clean run posts no review)"]
      else
        ["kody", "none", "not summoned on \($head | short)"]
      end;

  codex_row, coderabbit_row, kody_row | @tsv') \
  || { echo "✗ could not interpret what PR #$PR holds" >&2; exit 1; }

[[ $(wc -l <<<"$REPORT") -eq 3 ]] || { echo "✗ could not interpret what PR #$PR holds" >&2; exit 1; }
printf '%s\n' "$REPORT"
awk -F'\t' '$2 == "read" { found = 1 } END { exit !found }' <<<"$REPORT" && exit 0
exit 5
