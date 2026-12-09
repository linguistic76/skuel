#!/usr/bin/env bash
# Which reviewers have read a PR's head.
#
# The `codex-considered` label and a merge both stand on a review of the diff
# the PR has now. This script reads the PR and reports, for each reviewer,
# whether its review of that diff is on it. It reads; it writes nothing.
#
# A review is of one diff: a head, from a merge base, on a base branch. The
# script first establishes since when the PR has had the diff it has now
# (below), from facts GitHub records:
#
#   - when the PR took this head: the push that put it on the head branch
#     (the newest entry of the head repository's activity log, when it is for
#     this head), or the PR's opening when that came later;
#   - when the PR was last retargeted or its base force-pushed (issue events);
#   - when a push to the base branch last moved the merge base. A base that
#     fast-forwards to a commit in the PR's own history changes the diff and
#     raises no event, so the pushes to the base since the two moments above
#     are checked: was the merge base, from the base as it stood before them,
#     the one it is now? The log must reach the base's tip for that to be
#     answerable: when it does not, the read has failed.
#
# Then, per reviewer:
#
#   codex       The verdict comment request_codex_review.sh posts: a comment
#               whose first line is `<!-- codex-cli-review head=<head>
#               base=<base> merge-base=<GitHub's merge base of the two> …`, by
#               a User who is the repository's owner, a member or a
#               collaborator. The marker names the whole diff. The repository
#               is public: anyone may comment, so a comment by anyone else is
#               not a verdict.
#   coderabbit  Two facts together, both about this PR. Its latest check run of
#               this diff — app `coderabbitai`, named `CodeRabbit`, its details
#               link naming this PR (a check run belongs to the commit, which
#               two PRs can share), started since the PR had this diff —
#               concluded `success`; and its summary comment on the PR (the
#               first one `coderabbitai[bot]` wrote carrying its "summarize"
#               marker: it keeps one and edits it) was updated since that run
#               started and marks this head as covered:
#               `final_review_risk_coverage:{…"coveredCommitId":"<head>","kind":"reviewed"}`.
#               Neither alone is a read: a skipped review also ends the check,
#               a rate-limited one ends it `neutral`, and the comment keeps the
#               last head it covered. The marker and the link's shape are not
#               in CodeRabbit's documentation, so both are read strictly: a
#               comment or a link in another shape is not a read, never a
#               guess.
#   kody        Reviews only when summoned. A check run names no PR, so a Kody
#               run is this PR's when Kody opened a comment on this PR while it
#               ran. Its latest such run of this diff concluded `success` (a
#               clean Kody run posts no review object); or a review object by
#               `kody-ai[bot]` on the head was made since the PR had this diff.
#
# Usage:
#   scripts/review_evidence.sh <pr-number> <head-sha> <base-branch>
#
# Output: one line per reviewer, tab-separated — <reviewer> <state> <detail>.
#   read      its review of this diff is on the PR
#   running   its check run of this diff has not concluded
#   pending   coderabbit only: it has no check run of this diff yet
#             (detail of both: since when the PR has had this diff, which is
#             when the wait on the review began. While the log does not hold
#             the push that gave the PR this head, the first check to start on
#             the head since the PR opened stands in for it; empty while none
#             has started)
#   blocking  kody only: its latest review is CHANGES_REQUESTED
#   none      no review of this diff (detail: what was found instead)
#
# Exit codes: 0 at least one reviewer is `read` | 5 none is
#             1 usage, or the PR could not be read (a failed read is not `none`)

set -uo pipefail
export LC_ALL=C  # timestamps are compared as strings, byte by byte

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

# The last hundred pushes to a branch, newest first: <timestamp> <before>
# <after> per line, `-` for a field GitHub leaves out.
branch_activity() {
  local ref
  ref=$(jq -rn --arg r "refs/heads/$2" '$r | @uri') || return 1
  gh_read api "repos/$1/activity?ref=$ref&per_page=100" \
    --jq '.[] | [.timestamp // "-", .before // "-", .after // "-"] | @tsv'
}

# The merge base of the head and the base branch as it stood at one commit;
# `none` when there was no such commit (the push created the branch).
merge_base_from() {
  [[ "$1" =~ ^[0-9a-f]{40}$ && ! "$1" =~ ^0+$ ]] || { echo none; return 0; }
  gh_read api "repos/$REPO/compare/$1...$HEAD_SHA" --jq '.merge_base_commit.sha // "none"'
}

latest_of() { printf '%s\n' "$@" | sort | tail -n 1; }

WORK=$(mktemp -d) || exit 1
trap 'rm -rf "$WORK"' EXIT

# Each read lands in a file as a stream of one-line JSON objects (comment
# bodies are too large to pass as arguments); an empty stream is no rows.
#
# The check runs are read before the comments. A reviewer edits its comment
# and then ends its check run, so a run read as ended has its comment written
# by the time the comments are read; the other order could pair a run that
# just ended with the comment as it stood before, and read a finished review
# as one that covered nothing.
# filter=all: every attempt of every check, not only the newest per name.
gh_read api --paginate "repos/$REPO/commits/$HEAD_SHA/check-runs?filter=all&per_page=100" \
  --jq '.check_runs[] | {id: .id, name: .name, slug: .app.slug, details_url: .details_url, status: .status, conclusion: .conclusion, started_at: .started_at, completed_at: .completed_at} | tojson' > "$WORK/runs" \
  || { echo "✗ could not read the check runs on ${HEAD_SHA:0:8}" >&2; exit 1; }
gh_read api --paginate "repos/$REPO/issues/$PR/comments?per_page=100" \
  --jq '.[] | {login: .user.login, type: .user.type, association: .author_association, created_at: .created_at, updated_at: .updated_at, body: .body} | tojson' > "$WORK/comments" \
  || { echo "✗ could not read PR #$PR's comments" >&2; exit 1; }
gh_read api --paginate "repos/$REPO/pulls/$PR/reviews?per_page=100" \
  --jq '.[] | {login: .user.login, state: .state, commit_id: .commit_id, submitted_at: .submitted_at} | tojson' > "$WORK/reviews" \
  || { echo "✗ could not read PR #$PR's reviews" >&2; exit 1; }

# --- since when the PR has had this diff -------------------------------------

PR_ROW=$(gh_read api "repos/$REPO/pulls/$PR" \
  --jq '[.created_at // "", .head.repo.full_name // "", .head.ref // ""] | join("|")') \
  || { echo "✗ could not read PR #$PR" >&2; exit 1; }
IFS='|' read -r OPENED HEAD_REPO HEAD_REF <<<"$PR_ROW"

COMPARED=$(gh_read api "repos/$REPO/compare/$BASE...$HEAD_SHA" \
  --jq '[.merge_base_commit.sha // "", .base_commit.sha // ""] | join(" ")') || COMPARED=""
read -r MERGE_BASE BASE_TIP <<<"$COMPARED"
[[ "${MERGE_BASE:-}" =~ ^[0-9a-f]{40}$ && "${BASE_TIP:-}" =~ ^[0-9a-f]{40}$ ]] \
  || { echo "✗ could not read the merge base of $BASE and ${HEAD_SHA:0:8}" >&2; exit 1; }

# When the PR took this head: the push that put it on the head branch, or the
# PR's opening when that came later. Only the log's newest entry can say: an
# older entry for the same commit is an earlier visit to it. Unknown while the
# newest entry is for another commit.
TOOK_HEAD=""
if [[ -n "$HEAD_REPO" && -n "$HEAD_REF" ]]; then
  HEAD_PUSHES=$(branch_activity "$HEAD_REPO" "$HEAD_REF") \
    || { echo "✗ could not read the pushes to $HEAD_REF" >&2; exit 1; }
  PUSHED=$(awk -F'\t' -v head="$HEAD_SHA" 'NR == 1 && $3 == head { print $1 }' <<<"$HEAD_PUSHES")
  [[ -n "$PUSHED" ]] && TOOK_HEAD=$(latest_of "$PUSHED" "$OPENED")
fi

# When the PR was last retargeted, or its base force-pushed. Read from the
# issue events: GitHub documents `base_ref_changed` there, not on the timeline.
RETARGETED=$(gh_read api --paginate "repos/$REPO/issues/$PR/events?per_page=100" \
  --jq '.[] | select(.event == "base_ref_changed" or .event == "base_ref_force_pushed") | .created_at') \
  || { echo "✗ could not read PR #$PR's events" >&2; exit 1; }
RETARGETED=$(sort <<<"$RETARGETED" | tail -n 1)

# When a push to the base last moved the merge base. Only the pushes since
# the two moments above can matter (one in the same second as the later of
# them counts as since: stamps are whole seconds). Between force pushes (each an event above)
# a base only gains commits, and the merge base only moves forward with it: so
# when the base as it stood before the oldest of those pushes already had
# today's merge base, none of them moved it. Otherwise they are walked newest
# first, to the one before which the merge base was another commit.
FLOOR=$(latest_of "${TOOK_HEAD:-$OPENED}" "$RETARGETED")
BASE_PUSHES=$(branch_activity "$REPO" "$BASE") \
  || { echo "✗ could not read the pushes to $BASE" >&2; exit 1; }
[[ "$(head -n 1 <<<"$BASE_PUSHES" | cut -f3)" == "$BASE_TIP" ]] \
  || { echo "✗ could not read the pushes to $BASE: the log does not reach its tip ${BASE_TIP:0:8}" >&2; exit 1; }
RECENT=$(awk -F'\t' -v floor="$FLOOR" '($1 "") >= (floor "")' <<<"$BASE_PUSHES")
BASE_MOVED=""
if [[ -n "$RECENT" ]]; then
  OLDEST=$(tail -n 1 <<<"$RECENT")
  WAS=$(merge_base_from "$(cut -f2 <<<"$OLDEST")") \
    || { echo "✗ could not read the merge base of ${HEAD_SHA:0:8} and $BASE as it stood" >&2; exit 1; }
  if [[ "$WAS" != "$MERGE_BASE" ]]; then
    while IFS=$'\t' read -r at before _; do
      WAS=$(merge_base_from "$before") \
        || { echo "✗ could not read the merge base of ${HEAD_SHA:0:8} and $BASE as it stood at $at" >&2; exit 1; }
      if [[ "$WAS" != "$MERGE_BASE" ]]; then BASE_MOVED=$at; break; fi
    done <<<"$RECENT"
  elif (( $(wc -l <<<"$RECENT") >= 100 )); then
    # A full page, every push in it newer: older ones are out of sight, and
    # one of them may have moved the merge base. It has stood since this one.
    BASE_MOVED=$(cut -f1 <<<"$OLDEST")
  fi
fi

BASE_CHANGED=$(latest_of "$RETARGETED" "$BASE_MOVED")
# The wait on a review of this diff began when the PR had it. While the log
# does not hold the push, the first check to start on the head since the PR
# opened stands in; while none has started, the wait has not begun.
WAIT_FROM=$TOOK_HEAD
[[ -n "$WAIT_FROM" ]] || WAIT_FROM=$(jq -rs --arg opened "$OPENED" \
  '[.[].started_at | select(type == "string" and . >= $opened)] | min // ""' "$WORK/runs")
[[ -n "$WAIT_FROM" ]] && WAIT_FROM=$(latest_of "$WAIT_FROM" "$BASE_CHANGED")

# --- each reviewer -----------------------------------------------------------

REPORT=$(jq -r -n \
  --arg head "$HEAD_SHA" \
  --arg pr "$PR" \
  --arg took "${TOOK_HEAD:-$OPENED}" \
  --arg base_changed "$BASE_CHANGED" \
  --arg wait_from "$WAIT_FROM" \
  --arg verdict "<!-- codex-cli-review head=$HEAD_SHA base=$BASE merge-base=$MERGE_BASE " \
  --slurpfile comments "$WORK/comments" \
  --slurpfile runs "$WORK/runs" \
  --slurpfile reviews "$WORK/reviews" '
  def short: .[0:8];
  # ISO-8601 UTC stamps compare as strings. Check runs are taken in the order
  # they were created (their ids): a queued retry has no start yet.
  def latest: sort_by(.id // 0) | last;
  # A moment is since the PR had the diff it has now when it is not before the
  # PR took the head (stamps are whole seconds: a run can start in the second
  # the PR opens) and is after the last change of its base (a tie there could
  # be either side of it).
  def since_this_diff: . >= $took and . > $base_changed;
  # A run is of this diff when it started since then. One that has not started
  # yet will review whatever the PR holds when it does.
  def of_this_diff: (.started_at == null and .status != "completed") or ((.started_at // "") | since_this_diff);

  def codex_row:
    if ([$comments[] | select(.type == "User"
          and (.association == "OWNER" or .association == "MEMBER" or .association == "COLLABORATOR")
          and (.body | startswith($verdict)))] | length) > 0
    then ["codex", "read", "verdict comment for \($head | short)"]
    else ["codex", "none", "no verdict comment for \($head | short) against this base and merge base"] end;

  def coderabbit_row:
    [$runs[] | select(.slug == "coderabbitai" and .name == "CodeRabbit"
        and ((.details_url // "") | test("/pull/" + $pr + "([?#]|$)")))] as $mine
    | ([$mine[] | select(of_this_diff)] | latest) as $run
    # Its summary is the first comment it wrote with the marker: a later one
    # that quotes the summary is a reply.
    | ([$comments[] | select(.login == "coderabbitai[bot]" and .type == "Bot"
          and (.body | contains("<!-- This is an auto-generated comment: summarize by coderabbit.ai -->")))]
       | sort_by(.created_at // "") | first) as $summary
    | [$summary | select(. != null)
       | (.updated_at // "") as $updated
       | .body | match("final_review_risk_coverage:(\\{[^{}]*\\})"; "g").captures[0].string
       | (try fromjson catch empty)
       | select(type == "object" and .kind == "reviewed" and (.coveredCommitId | type) == "string")
       | {covered: .coveredCommitId, updated: $updated}] as $marks
    | if $run == null then
        ["coderabbit", "pending", $wait_from]
      elif $run.status != "completed" then
        ["coderabbit", "running", $wait_from]
      elif $run.conclusion == "success"
           and ([$marks[] | select(.covered == $head and .updated >= ($run.started_at // "~"))] | length) > 0 then
        ["coderabbit", "read", "summary comment covers \($head | short); check run success"]
      else
        ["coderabbit", "none",
         "check run \($run.conclusion // "unconcluded"); "
         + (if ($marks | length) == 0 then "no coverage marker on the PR"
            elif ([$marks[] | select(.covered == $head)] | length) == 0 then
              "summary comment covers \($marks | last | .covered | short), not \($head | short)"
            elif ([$marks[] | select(.covered == $head and .updated >= ($run.started_at // "~"))] | length) == 0 then
              "summary comment covers \($head | short), last updated before that run"
            else "summary comment covers \($head | short)" end)]
      end;

  def kody_row:
    [$reviews[] | select(.login == "kody-ai[bot]")] as $kody
    | [$runs[] | select(.slug == "kody-ai")] as $all
    | [$comments[] | select(.login == "kody-ai[bot]" and .type == "Bot") | .created_at // ""] as $opened
    # Its runs of this diff that are this PR-s: Kody opened a comment here
    # while the run was under way.
    | ([$all[] | select(.status == "completed" and ((.started_at // "") | since_this_diff)) | . as $r
        | select([$opened[] | select(. >= ($r.started_at // "~") and . <= ($r.completed_at // ""))] | length > 0)]
       | latest) as $run
    # A review object is this PR-s. It is of this diff when it was made since
    # the PR had it, by a run that started since then too (when runs are listed).
    | [$kody[] | select(.commit_id == $head and ((.submitted_at // "") | since_this_diff)) | . as $review
       | select(($all | length) == 0
           or ([$all[] | select(((.started_at // "") | since_this_diff)
                  and (.started_at // "~") <= $review.submitted_at)] | length) > 0)] as $here
    | if ($kody | length) > 0 and ($kody | last | .state) == "CHANGES_REQUESTED" then
        ["kody", "blocking", "latest review is CHANGES_REQUESTED"]
      elif ($here | length) > 0 then
        ["kody", "read", "review \($here | last | .state) on \($head | short)"]
      elif $run != null and $run.conclusion == "success" then
        ["kody", "read", "check run success on \($head | short) (a clean run posts no review)"]
      elif ([$all[] | select(.status != "completed")] | length) > 0 then
        ["kody", "running", $wait_from]
      else
        ["kody", "none", "not summoned on \($head | short)"]
      end;

  codex_row, coderabbit_row, kody_row | @tsv') \
  || { echo "✗ could not interpret what PR #$PR holds" >&2; exit 1; }

[[ $(wc -l <<<"$REPORT") -eq 3 ]] || { echo "✗ could not interpret what PR #$PR holds" >&2; exit 1; }
printf '%s\n' "$REPORT"
awk -F'\t' '$2 == "read" { found = 1 } END { exit !found }' <<<"$REPORT" && exit 0
exit 5
