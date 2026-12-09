#!/usr/bin/env bash
# Verify a PR is ready to merge. Every check is anchored to the PR's current
# head, and the PR is read again at the end: one that moved meanwhile is not
# ready.
#
#   1. CI Gate green.
#   2. Codex Review Gate green (the label; its name is historical — it means an
#      AI review of this head was considered).
#   3. A review of this head is on the PR — a Codex verdict, CodeRabbit's read,
#      or a summoned Kody's verdict (review_evidence.sh) — and the
#      `codex-considered` label says it was considered. The gate passes a PR
#      with no Python file and no label, so this is the check that holds a docs
#      or tooling PR to a real read and a recorded consideration.
#   4. The second reviewer: CodeRabbit reviews every push on its own. Its read
#      of this head passes; a review of it still running, or not yet started,
#      fails (wait for it) until the PR has had this diff for
#      CODERABBIT_WAIT_MINUTES; a review that ended without reading the head
#      (skipped, rate limited) is a warning — the merge then stands on check
#      3's reviewer, and the consideration note says CodeRabbit did not read
#      the head.
#   5. Kody, which reviews only when summoned: its CHANGES_REQUESTED fails.
#
# Usage: ./dev pre-merge <PR#>
#
# Exit codes: 0 all checks passed | 1 one or more checks failed

set -uo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

PR="${1:-}"
if [[ -z "$PR" || ! "$PR" =~ ^[0-9]+$ ]]; then
  echo "Usage: ./dev pre-merge <PR#>" >&2
  exit 1
fi

REPO="linguistic76/skuel"
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# How long a CodeRabbit review is waited on, from the stamp review_evidence.sh
# gives: since when the PR has had the diff it has now (the push that gave it
# this head, or a later change of its base). A review takes about nine minutes.
CODERABBIT_WAIT_MINUTES=30
failed=0

echo ""
echo "Pre-merge check: PR #${PR}"
echo "=============================="

ROW=$(gh api "repos/${REPO}/pulls/${PR}" --jq '.head.sha + " " + .base.ref' 2>/dev/null || echo "")
read -r SHA BASE <<<"$ROW"
if [[ ! "${SHA:-}" =~ ^[0-9a-f]{40}$ || -z "${BASE:-}" ]]; then
  echo -e "${RED}✗ Could not fetch PR #${PR} — is it open?${NC}" >&2
  exit 1
fi
# The diff is the head, the base and their merge base: a base branch that
# moves the merge base under its name changes it too.
merge_base_now() {
  gh api "repos/${REPO}/compare/${BASE}...${SHA}" --jq '.merge_base_commit.sha' 2>/dev/null || echo ""
}
MERGE_BASE=$(merge_base_now)
if [[ ! "$MERGE_BASE" =~ ^[0-9a-f]{40}$ ]]; then
  echo -e "${RED}✗ Could not read the merge base of ${BASE} and ${SHA:0:8}${NC}" >&2
  exit 1
fi

# 1. CI Gate (check-run, required)
echo ""
echo "1. CI Gate..."
CI_GATE=$(gh api "repos/${REPO}/commits/${SHA}/check-runs?per_page=100" \
  --jq '[.check_runs[] | select(.name == "CI Gate")] | first | .conclusion // "pending"' \
  2>/dev/null || echo "error")
if [[ "$CI_GATE" == "success" ]]; then
  echo -e "   ${GREEN}✓ CI Gate: success${NC}"
elif [[ "$CI_GATE" == "pending" || "$CI_GATE" == "null" ]]; then
  echo -e "   ${YELLOW}⚠ CI Gate: still running${NC}"
  failed=1
else
  echo -e "   ${RED}✗ CI Gate: ${CI_GATE}${NC}"
  failed=1
fi

# The label, read from the PR itself: the gate's status is posted by a workflow
# run, which trails a comment or a push by seconds to minutes.
LABEL_SET=0
LABELS=$(gh api --paginate "repos/${REPO}/issues/${PR}/labels?per_page=100" --jq '.[].name' 2>/dev/null) || LABEL_SET=unread
[[ "$LABEL_SET" == 0 ]] && grep -Fxq codex-considered <<<"$LABELS" && LABEL_SET=1

# 2. Codex Review Gate (commit status, required)
echo ""
echo "2. Codex Review Gate..."
CODEX_GATE=$(gh api "repos/${REPO}/commits/${SHA}/statuses" \
  --jq '[.[] | select(.context == "Codex Review Gate")] | first | .state // "pending"' \
  2>/dev/null || echo "error")
if [[ "$CODEX_GATE" == "success" ]]; then
  echo -e "   ${GREEN}✓ Codex Review Gate: success${NC}"
elif [[ "$CODEX_GATE" == "failure" ]]; then
  # Distinguish "no review considered yet" from "label set, gate not caught up".
  if [[ "$LABEL_SET" == 1 ]]; then
    echo -e "   ${YELLOW}⚠ Codex Review Gate: failure but codex-considered is set (label may be stale)${NC}"
  else
    echo -e "   ${RED}✗ Codex Review Gate: failure — review the head (scripts/request_codex_review.sh ${PR}), consider it, then scripts/apply_codex_considered.sh${NC}"
  fi
  failed=1
else
  echo -e "   ${YELLOW}⚠ Codex Review Gate: ${CODEX_GATE}${NC}"
  failed=1
fi

# Which reviewers have read this head: one read of the PR, used by checks 3-5.
EVIDENCE=$("$SCRIPT_DIR/review_evidence.sh" "$PR" "$SHA" "$BASE" 2>/dev/null); EVIDENCE_RC=$?
state_of() { awk -F'\t' -v r="$1" '$1 == r { print $2 }' <<<"$EVIDENCE"; }
detail_of() { awk -F'\t' -v r="$1" '$1 == r { print $3 }' <<<"$EVIDENCE"; }

# 3. A review of this head is on the PR.
echo ""
echo "3. A review of this head (${SHA:0:8})..."
if (( EVIDENCE_RC == 0 )); then
  READERS=$(awk -F'\t' '$2 == "read" { printf "%s%s", sep, $1; sep = ", " }' <<<"$EVIDENCE")
  echo -e "   ${GREEN}✓ read by: ${READERS}${NC}"
  # A review is considered when the label says so, whichever reviewer read the
  # head and whatever the PR changes. The gate's status is no proof of it: a PR
  # with no Python file is green with no label at all, and a status posted
  # before a comment or a push is stale until a workflow run catches up.
  if [[ "$LABEL_SET" == unread ]]; then
    echo -e "   ${RED}✗ the PR's labels could not be read — re-run${NC}"
    failed=1
  elif [[ "$LABEL_SET" != 1 ]]; then
    echo -e "   ${RED}✗ the review of this head is not marked considered (no codex-considered label) — answer its findings in the consideration note, then scripts/apply_codex_considered.sh ${PR} 600 ${SHA} ${BASE}${NC}"
    failed=1
  fi
elif (( EVIDENCE_RC == 5 )); then
  echo -e "   ${RED}✗ no reviewer has read this head — run scripts/request_codex_review.sh ${PR}, or wait for CodeRabbit's review of it${NC}"
  failed=1
else
  echo -e "   ${RED}✗ could not read which reviewers have read this head — re-run${NC}"
  failed=1
fi

# 4. The second reviewer (CodeRabbit).
echo ""
echo "4. CodeRabbit (second reviewer)..."
case "$(state_of coderabbit)" in
  read)
    echo -e "   ${GREEN}✓ CodeRabbit read this head ($(detail_of coderabbit))${NC}" ;;
  running | pending)
    # Its review of this head is under way, or has not started: either way it
    # is waited on until the PR has had this diff for CODERABBIT_WAIT_MINUTES.
    if [[ "$(state_of coderabbit)" == running ]]; then
      DOING="is still reviewing this head" UNDONE="review of this head is still running"
    else
      DOING="has not started on this head" UNDONE="review of this head has not started"
    fi
    # jq reads the stamp: `date -d` is GNU's alone.
    WAITED=$(jq -rn --arg since "$(detail_of coderabbit)" \
      '((now - ($since | fromdateiso8601)) / 60) | floor' 2>/dev/null || echo "")
    if [[ ! "$WAITED" =~ ^-?[0-9]+$ ]]; then
      # The push that gave the PR this head is not on record yet.
      echo -e "   ${RED}✗ CodeRabbit ${DOING}, and when the PR took this head is not on record yet — wait for it${NC}"
      failed=1
    elif (( WAITED >= CODERABBIT_WAIT_MINUTES )); then
      echo -e "   ${YELLOW}⚠ CodeRabbit's ${UNDONE} ${CODERABBIT_WAIT_MINUTES} minutes on — not waited on; say in the consideration note that it did not read the head${NC}"
    else
      echo -e "   ${RED}✗ CodeRabbit ${DOING} — wait for it (a review takes about nine minutes), then read it${NC}"
      failed=1
    fi ;;
  none)
    echo -e "   ${YELLOW}⚠ CodeRabbit has not read this head ($(detail_of coderabbit)) — say so in the consideration note${NC}" ;;
  *)
    echo -e "   ${YELLOW}⚠ CodeRabbit's state could not be read${NC}" ;;
esac

# 5. Kody reviews only when summoned; nothing is printed while it is not.
case "$(state_of kody)" in
  blocking)
    echo ""
    echo "5. Kody..."
    echo -e "   ${RED}✗ Kody has CHANGES_REQUESTED — address its findings, then summon it again${NC}"
    failed=1 ;;
  read)
    echo ""
    echo "5. Kody..."
    echo -e "   ${GREEN}✓ Kody: $(detail_of kody)${NC}" ;;
  running)
    echo ""
    echo "5. Kody..."
    echo -e "   ${YELLOW}⚠ Kody's review of this head is in progress${NC}" ;;
esac

# Every check above is of the head, base and merge base read at the start.
NOW=$(gh api "repos/${REPO}/pulls/${PR}" --jq '.head.sha + " " + .base.ref' 2>/dev/null || echo "")
if [[ "$NOW" != "$SHA $BASE" || "$(merge_base_now)" != "$MERGE_BASE" ]]; then
  echo ""
  echo -e "${RED}✗ PR #${PR} moved, or could not be read again, while this ran — re-run${NC}"
  failed=1
fi

echo ""
echo "=============================="
if [[ $failed -eq 1 ]]; then
  echo -e "${RED}✗ Not ready to merge. Resolve the failures above first.${NC}"
  exit 1
else
  echo -e "${GREEN}✓ Ready to merge:${NC}"
  echo "  gh pr merge ${PR} --squash --delete-branch"
  exit 0
fi
