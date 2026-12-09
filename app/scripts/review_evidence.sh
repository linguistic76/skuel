#!/usr/bin/env bash
# Which reviewers have read a PR's head.
#
# The `codex-considered` label and a merge both stand on a review of the head
# the PR has now. This script reads the PR and reports, for each reviewer,
# whether its review of that head is on it. It reads; it writes nothing.
#
# A review is of one diff: a head, from a merge base, on a base branch. So each
# reviewer's evidence is held to the diff the PR has now, as far as what the
# reviewer leaves on GitHub allows.
#
#   codex       The verdict comment request_codex_review.sh posts: a comment
#               whose first line is `<!-- codex-cli-review head=<head>
#               base=<base> merge-base=<GitHub's merge base of the two> …`, by
#               a User who is the repository's owner, a member or a
#               collaborator. The repository is public: anyone may comment, so
#               a comment by anyone else is not a verdict.
#   coderabbit  Two facts together, both about this PR. Its latest check run on
#               the head (app `coderabbitai`, whose details link names this PR:
#               a check run belongs to the commit, which two PRs can share)
#               concluded `success`; and its one summary comment on the PR, by
#               `coderabbitai[bot]`, was updated since that run started and
#               marks this head as covered:
#               `final_review_risk_coverage:{…"coveredCommitId":"<head>","kind":"reviewed"}`.
#               Neither alone is a read: a skipped review also ends the check,
#               a rate-limited one ends it `neutral`, and the comment keeps the
#               last head it covered. The marker and the link's shape are not
#               in CodeRabbit's documentation, so both are read strictly: a
#               comment or a link in another shape is not a read, never a
#               guess. Its marker names no base, so the run must have STARTED
#               after the PR's last change of base (a retarget, or a force push
#               of the base branch): one that started before reviewed another
#               diff, whenever it ended.
#   kody        Reviews only when summoned. Its latest check run on the head
#               started after the PR's last change of base, and either a review
#               object by `kody-ai[bot]` on the head made after that change, or
#               (a clean Kody run posts no review object) that run concluding
#               `success` with the comment Kody opens on this PR when the run
#               starts. A check run names no PR; the comment is what binds it.
#
# Usage:
#   scripts/review_evidence.sh <pr-number> <head-sha> <base-branch>
#
# Output: one line per reviewer, tab-separated — <reviewer> <state> <detail>.
#   read      its review of this head is on the PR
#   running   its check run on this head has not concluded
#   pending   coderabbit only: it has no check run for this PR on the head yet
#             (detail of both: when the wait on it began — a running review's
#             first run for this PR on the head, a pending one's first check
#             on the head; empty while nothing has started)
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
  --jq '.[] | {login: .user.login, type: .user.type, association: .author_association, created_at: .created_at, updated_at: .updated_at, body: .body} | tojson' > "$WORK/comments" \
  || { echo "✗ could not read PR #$PR's comments" >&2; exit 1; }
# filter=all: every attempt of every check. The default keeps only the newest
# run per check name, which drops the first attempt of a check that was re-run
# and with it the start a wait is counted from.
gh_read api --paginate "repos/$REPO/commits/$HEAD_SHA/check-runs?filter=all&per_page=100" \
  --jq '.check_runs[] | {id: .id, slug: .app.slug, details_url: .details_url, status: .status, conclusion: .conclusion, started_at: .started_at, completed_at: .completed_at} | tojson' > "$WORK/runs" \
  || { echo "✗ could not read the check runs on ${HEAD_SHA:0:8}" >&2; exit 1; }
# When the PR's base last changed (a retarget, or a force push of its base),
# and when its head was last force-pushed. Read from the issue events: GitHub
# documents `base_ref_changed` there and not on the timeline endpoint.
gh_read api --paginate "repos/$REPO/issues/$PR/events?per_page=100" \
  --jq '.[] | select(.event == "base_ref_changed" or .event == "base_ref_force_pushed" or .event == "head_ref_force_pushed") | {event: .event, at: .created_at} | tojson' > "$WORK/moves" \
  || { echo "✗ could not read PR #$PR's events" >&2; exit 1; }
OPENED=$(gh_read api "repos/$REPO/pulls/$PR" --jq '.created_at // ""') \
  || { echo "✗ could not read PR #$PR" >&2; exit 1; }
MERGE_BASE=$(gh_read api "repos/$REPO/compare/$BASE...$HEAD_SHA" --jq '.merge_base_commit.sha') \
  && [[ "$MERGE_BASE" =~ ^[0-9a-f]{40}$ ]] \
  || { echo "✗ could not read the merge base of $BASE and ${HEAD_SHA:0:8}" >&2; exit 1; }
gh_read api --paginate "repos/$REPO/pulls/$PR/reviews?per_page=100" \
  --jq '.[] | {login: .user.login, state: .state, commit_id: .commit_id, submitted_at: .submitted_at} | tojson' > "$WORK/reviews" \
  || { echo "✗ could not read PR #$PR's reviews" >&2; exit 1; }

REPORT=$(jq -r -n \
  --arg head "$HEAD_SHA" \
  --arg pr "$PR" \
  --arg opened "$OPENED" \
  --arg verdict "<!-- codex-cli-review head=$HEAD_SHA base=$BASE merge-base=$MERGE_BASE " \
  --slurpfile comments "$WORK/comments" \
  --slurpfile runs "$WORK/runs" \
  --slurpfile moves "$WORK/moves" \
  --slurpfile reviews "$WORK/reviews" '
  def short: .[0:8];
  # ISO-8601 UTC stamps compare as strings. Check runs are taken in the order
  # they were created (their ids): a queued retry has no start yet.
  def latest: sort_by(.id // 0) | last;
  ([$moves[] | select(.event != "head_ref_force_pushed") | .at] | max) as $base_changed
  # The clock a wait on CodeRabbit is counted from. A review under way is
  # timed from its own first run for this PR on the head (review_started_at,
  # below): a stamp that belongs to this PR, and that a retry does not move.
  # A review with no run yet has no stamp of its own, so it is timed from
  # checks_began: the first check run on the head started since the PR was
  # opened or its head last force-pushed (checks start within seconds of a
  # push), so a commit another PR had checked earlier does not count. It is
  # empty while no check has started: the wait has not begun. A head
  # fast-forwarded to a commit checked elsewhere while this PR was open reads
  # early there, for the minute until the review has a run of its own; that
  # push also starts CI again, which holds the merge meanwhile.
  | ([$opened, ($moves[] | select(.event == "head_ref_force_pushed") | .at)] | max) as $took_head
  | def checks_began: ([$runs[].started_at | select(type == "string" and . >= $took_head)] | min) // "";
  # A check run reviewed the diff the PR has now only when it started after
  # the base last changed.
  def on_this_base: $base_changed == null or (. != null and (.started_at // "") > $base_changed);
  def stale_note: if . != null and (on_this_base | not) then " (started before the base changed)" else "" end;

  def codex_row:
    if ([$comments[] | select(.type == "User"
          and (.association == "OWNER" or .association == "MEMBER" or .association == "COLLABORATOR")
          and (.body | startswith($verdict)))] | length) > 0
    then ["codex", "read", "verdict comment for \($head | short)"]
    else ["codex", "none", "no verdict comment for \($head | short) against this base and merge base"] end;

  def coderabbit_row:
    [$runs[] | select(.slug == "coderabbitai"
        and ((.details_url // "") | test("/pull/" + $pr + "([?#]|$)")))] as $mine
    | ($mine | latest) as $run
    | def review_started_at:
        ([$mine[].started_at | select(type == "string" and . >= $took_head)] | min) // checks_began;
      [$comments[] | select(.login == "coderabbitai[bot]" and .type == "Bot")
       | (.updated_at // "") as $updated
       | .body | match("final_review_risk_coverage:(\\{[^{}]*\\})"; "g").captures[0].string
       | (try fromjson catch empty)
       | select(type == "object" and .kind == "reviewed" and (.coveredCommitId | type) == "string")
       | {covered: .coveredCommitId, updated: $updated}] as $marks
    | if $run == null then
        ["coderabbit", "pending", checks_began]
      elif $run.status != "completed" then
        ["coderabbit", "running", review_started_at]
      elif $run.conclusion == "success" and ($run | on_this_base)
           and ([$marks[] | select(.covered == $head and .updated >= ($run.started_at // "~"))] | length) > 0 then
        ["coderabbit", "read", "summary comment covers \($head | short); check run success"]
      else
        ["coderabbit", "none",
         "check run \($run.conclusion // "unconcluded")\($run | stale_note); "
         + (if ($marks | length) == 0 then "no coverage marker on the PR"
            elif ([$marks[] | select(.covered == $head)] | length) == 0 then
              "summary comment covers \($marks | last | .covered | short), not \($head | short)"
            elif ([$marks[] | select(.covered == $head and .updated >= ($run.started_at // "~"))] | length) == 0 then
              "summary comment covers \($head | short), last updated before that run"
            else "summary comment covers \($head | short)" end)]
      end;

  def kody_row:
    [$reviews[] | select(.login == "kody-ai[bot]")] as $kody
    | ([$runs[] | select(.slug == "kody-ai")] | latest) as $run
    | [$kody[] | select(.commit_id == $head
          and ($base_changed == null or ((.submitted_at // "") > $base_changed)))] as $here
    | if ($kody | length) > 0 and ($kody | last | .state) == "CHANGES_REQUESTED" then
        ["kody", "blocking", "latest review is CHANGES_REQUESTED"]
      elif $run != null and $run.status != "completed" then
        ["kody", "running", checks_began]
      elif ($here | length) > 0 and ($run | on_this_base) then
        ["kody", "read", "review \($here | last | .state) on \($head | short)"]
      elif $run != null and $run.conclusion == "success" and ($run | on_this_base)
           and ([$comments[] | select(.login == "kody-ai[bot]" and .type == "Bot"
                  and (.created_at // "") >= ($run.started_at // "~")
                  and (.created_at // "") <= ($run.completed_at // ""))] | length) > 0 then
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
