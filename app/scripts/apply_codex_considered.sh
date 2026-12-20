#!/usr/bin/env bash
# Apply the `codex-considered` label race-safely and confirm the gate goes green.
#
# WHEN TO RUN: after a review of the PR's head was read and considered. The
# label says "an AI review of this head was considered" (its name is
# historical: Codex is the standard review, not the only one).
#
# WHAT IT REQUIRES: a review of the head it is told, on the PR. It asks
# review_evidence.sh, and refuses (exit 5, nothing labeled) unless one of the
# reviewers has read that head: a Codex verdict comment for the head, base and
# merge base, CodeRabbit's summary comment covering the head with its check run
# concluded `success`, or a summoned Kody's verdict on the head (the exact
# evidence is review_evidence.sh's header). It prints which. Whether
# each finding was answered is the consideration note's business, not this
# script's.
#
# THE RACE: the Codex Review Gate workflow (.github/workflows/codex-gate.yml)
# removes `codex-considered` when it processes a `synchronize` event, or an
# `edited` event that changed the base. Workflow runs are queued, not instant —
# so a gate run still in flight from the LAST push strips the label even when
# the label was applied AFTER that push. The
# label then silently vanishes and the gate reads RED at merge time. Re-adding
# once no runs are in flight sticks.
#
# So the race-safe sequence, all in-script:
#   1. wait for any in-flight "Codex Review Gate" runs on the PR head SHA to
#      complete (these are the pull_request-event runs that can strip the label),
#   2. apply the label (idempotent if already present),
#   3. poll the "Codex Review Gate" COMMIT STATUS on the head SHA until it
#      reports success, re-adding the label ONCE if something still strips it.
# It labels only the head and base it is told were reviewed: it refuses from
# the start when the PR's head or base is another (a push or a retarget that
# lands between the review and this call is never labeled), and aborts if
# either changes mid-flight — new code, or a diff against another base, must be
# re-reviewed and re-considered, not auto-labeled. So does a base branch that
# moves the merge base under the same name. The PR is read again just before
# the label is written and just after; a label this run wrote on a PR that had
# already moved is removed again.
#
# Like request_codex_review.sh, all waiting lives in this portable bash
# primitive (harness-agnostic), and all gh calls go through a 401-retry wrapper.
#
# Usage:
#   scripts/apply_codex_considered.sh <pr-number> <deadline-seconds> <reviewed-head-sha> <reviewed-base-branch>
# request_codex_review.sh passes the head and base it reviewed, and prints the
# command with them.
#
# Exit codes: 0 gate green with label | 3 timeout (gate NOT confirmed green)
#             4 the PR's head or base is not the reviewed one, or moved
#               (nothing labeled, or the label this run wrote removed)
#             5 no reviewer has read that head (nothing labeled)
#             1 usage / API failure

set -uo pipefail

REPO="linguistic76/skuel"
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PR="${1:-}"
DEADLINE="${2:-}"
EXPECTED="${3:-}"
EXPECTED_BASE="${4:-}"
POLL_INTERVAL=15

if [[ $# -ne 4 || ! "$PR" =~ ^[0-9]+$ ]]; then
  echo "usage: $0 <pr-number> <deadline-seconds> <reviewed-head-sha> <reviewed-base-branch>" >&2
  exit 1
fi
if [[ ! "$EXPECTED" =~ ^[0-9a-f]{40}$ || ! "$EXPECTED_BASE" =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "✗ name the reviewed head as a full 40-character sha and the base as a branch (got: $EXPECTED / $EXPECTED_BASE)" >&2
  exit 1
fi
if [[ ! "$DEADLINE" =~ ^[0-9]+$ ]] || (( DEADLINE < POLL_INTERVAL )); then
  echo "✗ deadline must be an integer >= ${POLL_INTERVAL}s (got: $DEADLINE)" >&2
  exit 1
fi

# --- resilient gh ----------------------------------------------------------

TOK=""
acquire_token() {
  for _ in 1 2 3; do
    TOK=$(gh auth token 2>/dev/null) && [[ -n "$TOK" ]] && return 0
    sleep 2
  done
  return 1
}

# A call's stdout is its answer and its stderr only diagnosis: gh writes notices
# to stderr (a polling hint on pull-request reads, for one), so a merged stream
# turns every count into a non-number and every head sha into prose.
gh_retry() {
  local out err errf
  errf=$(mktemp) || return 1
  for _ in 1 2 3; do
    if out=$(GH_TOKEN="$TOK" gh "$@" 2>"$errf"); then
      rm -f "$errf"
      printf '%s' "$out"
      return 0
    fi
    err=$(<"$errf")
    if [[ "$out$err" == *"401"* || "$out$err" == *"Requires authentication"* ]]; then
      sleep 5
      acquire_token || true
      continue
    fi
    break
  done
  rm -f "$errf"
  printf '%s\n%s\n' "$out" "$err" >&2
  return 1
}

acquire_token || { echo "✗ could not read gh auth token" >&2; exit 1; }

# --- primitives ------------------------------------------------------------

# "<head sha> <base branch>" of the PR, one read.
head_and_base() {
  gh_retry api "repos/$REPO/pulls/$PR" --jq '.head.sha + " " + .base.ref'
}

# GitHub's merge base of the reviewed head and base: with them, the diff.
merge_base() {
  gh_retry api "repos/$REPO/compare/$EXPECTED_BASE...$EXPECTED" --jq '.merge_base_commit.sha'
}

# Count queued/in-progress "Codex Review Gate" workflow runs on the head SHA.
# These are the pull_request-event runs (synchronize/edited/labeled/…) —
# exactly the ones that strip the label on a push or a change of base.
# issue_comment-event runs carry the default branch's SHA, so they never match
# this filter (and they never remove the label anyway).
inflight_gate_runs() {
  local sha="$1"
  gh_retry api "repos/$REPO/actions/runs?head_sha=$sha&per_page=100" \
    --jq '[.workflow_runs[] | select(.name == "Codex Review Gate") | select(.status != "completed")] | length'
}

# Latest "Codex Review Gate" commit status on the SHA (combined-status endpoint
# returns the newest status per context). Prints success/failure/pending, or
# "none" when the gate has not posted a status on this SHA yet.
gate_status() {
  local sha="$1"
  gh_retry api "repos/$REPO/commits/$sha/status" \
    --jq '[.statuses[] | select(.context == "Codex Review Gate")] | (.[0].state // "none")'
}

# Every page of the PR's labels, one name per line.
label_present() {
  local labels
  labels=$(gh_retry api --paginate "repos/$REPO/issues/$PR/labels?per_page=100" --jq '.[].name') || return 2
  grep -Fxq codex-considered <<<"$labels"
}

apply_label() {
  gh_retry api "repos/$REPO/issues/$PR/labels" -f "labels[]=codex-considered" --jq '.[0].name' >/dev/null
}

remove_label() {
  gh_retry api --method DELETE "repos/$REPO/issues/$PR/labels/codex-considered" >/dev/null
}

# The PR moved: this run's consideration is of another diff. The gate drops
# the label on a push or a retarget that comes after it. One that came just
# before this run's write is past the gate already, and shows at the first
# read of the PR after the write: the label this run wrote then comes off
# again, or it would sit on a diff nobody considered.
abort_moved() {
  echo "✗ the PR moved from ${SHA:0:8} against $EXPECTED_BASE (merge base ${MERGE_BASE:0:8})" >&2
  echo "  to ${CUR:0:8} against ${CUR_BASE:-?} (merge base ${CUR_MERGE_BASE:0:8}) — the consideration" >&2
  echo "  no longer applies. Re-review (request_codex_review.sh), then re-run this." >&2
  if (( UNCONFIRMED_WRITE )); then
    if remove_label; then
      echo "  The label this run wrote is removed." >&2
    else
      echo "  ✗ the label this run wrote could NOT be removed — remove codex-considered from PR #$PR by hand." >&2
    fi
  fi
  exit 4
}

# Read the PR again. 0: it has the reviewed head, base and merge base | 1: a
# read failed | exits through abort_moved when it has another.
still_the_reviewed_pr() {
  local row
  row=$(head_and_base) || row=""
  CUR="" CUR_BASE="" CUR_MERGE_BASE=$MERGE_BASE
  read -r CUR CUR_BASE <<<"$row"
  [[ -n "$CUR" && -n "$CUR_BASE" ]] || return 1
  [[ "$CUR" == "$SHA" && "$CUR_BASE" == "$EXPECTED_BASE" ]] || abort_moved
  CUR_MERGE_BASE=$(merge_base) || return 1
  [[ "$CUR_MERGE_BASE" =~ ^[0-9a-f]{40}$ ]] || return 1
  [[ "$CUR_MERGE_BASE" == "$MERGE_BASE" ]] || abort_moved
  UNCONFIRMED_WRITE=0
  return 0
}

# --- main ------------------------------------------------------------------

ROW=$(head_and_base) || ROW=""
read -r SHA CUR_BASE <<<"$ROW"
[[ -n "$SHA" && -n "$CUR_BASE" ]] || { echo "✗ could not resolve PR #$PR head SHA and base" >&2; exit 1; }
if [[ "$SHA" != "$EXPECTED" || "$CUR_BASE" != "$EXPECTED_BASE" ]]; then
  echo "✗ PR #$PR is ${SHA:0:8} against $CUR_BASE, not the reviewed ${EXPECTED:0:8} against $EXPECTED_BASE — nothing labeled." >&2
  echo "  Review what the PR now holds (request_codex_review.sh), then label it." >&2
  exit 4
fi
# The merge base the evidence below is read for. A base branch that moves it
# afterwards (a rewrite, or a fast-forward into the PR's own history) changes
# the diff under the same head and base name.
MERGE_BASE=$(merge_base) && [[ "$MERGE_BASE" =~ ^[0-9a-f]{40}$ ]] \
  || { echo "✗ could not read the merge base of $EXPECTED_BASE and ${SHA:0:8}" >&2; exit 1; }
echo "▶ PR #$PR @ ${SHA:0:8} against $CUR_BASE — race-safe codex-considered application"

# The label stands on a review of this head. A failed read is not "no review":
# it is exit 1, and nothing is labeled either way. It is read here, before any
# waiting, and again at each moment the label is written: the wait for gate
# runs can last minutes, and a base branch rewritten in them is another diff.
require_review_of_head() {
  local evidence rc
  evidence=$("$SCRIPT_DIR/review_evidence.sh" "$PR" "$SHA" "$EXPECTED_BASE"); rc=$?
  if (( rc == 5 )); then
    echo "✗ no reviewer has read ${SHA:0:8} — nothing labeled:" >&2
    awk -F'\t' '{ printf "    %-10s %s (%s)\n", $1, $2, $3 }' <<<"$evidence" >&2
    echo "  Review it (request_codex_review.sh), or ask CodeRabbit or Kody for a review of this head." >&2
    exit 5
  elif (( rc != 0 )); then
    echo "✗ could not read which reviewers have read ${SHA:0:8} — nothing labeled." >&2
    exit 1
  fi
  READ_BY=$(awk -F'\t' '$2 == "read" { printf "%s%s", sep, $1; sep = ", " }' <<<"$evidence")
}
require_review_of_head
echo "✓ ${SHA:0:8} read by: $READ_BY"

ELAPSED=0
READDED=0
LABELED=0
UNCONFIRMED_WRITE=0

while (( ELAPSED < DEADLINE )); do
  # A new push means new code, a retarget another diff: the prior
  # consideration no longer applies. A failed read of the PR is not an
  # unchanged PR: nothing is done until it is read.
  if ! still_the_reviewed_pr; then
    echo "  … ${ELAPSED}s / ${DEADLINE}s (PR read FAILED — retrying)" >&2
    sleep "$POLL_INTERVAL"; ELAPSED=$(( ELAPSED + POLL_INTERVAL ))
    continue
  fi

  # Phase 1: drain in-flight gate runs before touching the label.
  INFLIGHT=$(inflight_gate_runs "$SHA") || INFLIGHT=""
  if [[ ! "$INFLIGHT" =~ ^[0-9]+$ ]]; then
    echo "  … ${ELAPSED}s / ${DEADLINE}s (run-list read FAILED — retrying)" >&2
  elif (( INFLIGHT > 0 )); then
    echo "  … ${ELAPSED}s / ${DEADLINE}s ($INFLIGHT gate run(s) in flight — label would be race-stripped)" >&2
  else
    # Phase 2: no runs in flight — apply (or re-apply once) the label.
    # An unreadable label list is NOT a stripped label: a failed read is not
    # an empty answer — never spend the one re-add budget on an API blip.
    # ON_NOW: the label was seen on the PR, or written, in this pass.
    ON_NOW=0
    label_present; LP=$?
    if (( LP == 2 )); then
      echo "  … ${ELAPSED}s / ${DEADLINE}s (label read FAILED — retrying)" >&2
    elif (( LP == 0 )); then
      LABELED=1
      ON_NOW=1
    else
      if (( LABELED && READDED )); then
        echo "✗ label stripped again after one re-add — something keeps removing it;" >&2
        echo "  inspect the PR's gate runs before forcing it." >&2
        exit 3
      fi
      # The label is written for the PR as it is at the write: the evidence is
      # read, then the PR once more (reading the evidence takes seconds), and
      # once more straight after the write.
      require_review_of_head
      if ! still_the_reviewed_pr; then
        echo "  … ${ELAPSED}s / ${DEADLINE}s (PR read FAILED before the label was written — retrying)" >&2
      elif apply_label; then
        UNCONFIRMED_WRITE=1
        (( LABELED )) && { READDED=1; echo "  ↺ label was stripped — re-added once" >&2; }
        LABELED=1
        ON_NOW=1
        echo "✓ codex-considered applied"
        still_the_reviewed_pr || true
      else
        echo "  … ${ELAPSED}s / ${DEADLINE}s (label apply FAILED — retrying)" >&2
      fi
    fi

    # Phase 3: the label is on — wait for the labeled-event run to post a
    # green status. A gate green with no label on the PR (it passes a PR with
    # no Python file) is not this script's success.
    if (( ON_NOW )); then
      STATE=$(gate_status "$SHA") || STATE="unreadable"
      case "$STATE" in
        success)
          # Green is reported for the PR as it is now: one more read of it.
          # A failed read goes round the loop again.
          if still_the_reviewed_pr; then
            echo "✓ Codex Review Gate is GREEN on ${SHA:0:8} — safe to merge"
            exit 0
          fi ;;
        *)
          echo "  … ${ELAPSED}s / ${DEADLINE}s (gate status: $STATE)" >&2 ;;
      esac
    fi
  fi

  sleep "$POLL_INTERVAL"; ELAPSED=$(( ELAPSED + POLL_INTERVAL ))
done

echo "▶ gate not confirmed green after ${DEADLINE}s. The label may be applied but"
echo "  UNVERIFIED — re-run this script, and re-check labels + gate before merging."
if (( UNCONFIRMED_WRITE )); then
  # The write landed and no read of the PR after it did: a PR that had moved
  # by then holds a label nothing will take off.
  echo "  ✗ this run wrote the label and could not read the PR after it. If PR #$PR is no longer" >&2
  echo "    ${SHA:0:8} against $EXPECTED_BASE (merge base ${MERGE_BASE:0:8}), remove codex-considered from it by hand." >&2
fi
exit 3
