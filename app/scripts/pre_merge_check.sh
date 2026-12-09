#!/usr/bin/env bash
# Verify a PR is ready to merge. Every check is anchored to the PR's current
# head:
#
#   1. CI Gate green.
#   2. Codex Review Gate green (the label; its name is historical — it means an
#      AI review of this head was considered).
#   3. A review of this head is on the PR: a Codex verdict, CodeRabbit's read,
#      or a summoned Kody's verdict (review_evidence.sh). The gate passes a PR
#      with no Python file and no verdict, so this is the check that holds a
#      docs or tooling PR to a real read.
#   4. The second reviewer: CodeRabbit reviews every push on its own. Its read
#      of this head passes; a review of it still running fails (wait for it)
#      until CODERABBIT_WAIT_MINUTES after the push; no read at all is a
#      warning — the merge then stands on check 3's reviewer, and the
#      consideration note says CodeRabbit did not read the head.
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
# How long after the push a CodeRabbit review of the head is waited on. The
# push is read as the start of the head's first check run, so a review that
# starts late or is restarted does not move it. A review takes about nine
# minutes. When the start cannot be read, the review is not waited on.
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
  LABELS=$(gh api "repos/${REPO}/issues/${PR}/labels" --jq '[.[].name] | join(",")' 2>/dev/null || echo "")
  if [[ ",$LABELS," == *",codex-considered,"* ]]; then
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
  running)
    STARTED_AT=$(detail_of coderabbit)
    STARTED=""
    [[ -n "$STARTED_AT" ]] && STARTED=$(date -d "$STARTED_AT" +%s 2>/dev/null || echo "")
    if [[ -z "$STARTED" ]]; then
      echo -e "   ${YELLOW}⚠ CodeRabbit's review of this head is running, and when the head was pushed could not be read — not waited on; say in the consideration note that it did not read the head${NC}"
    elif (( ($(date +%s) - STARTED) / 60 >= CODERABBIT_WAIT_MINUTES )); then
      echo -e "   ${YELLOW}⚠ CodeRabbit's review of this head is still running ${CODERABBIT_WAIT_MINUTES} minutes after the push — not waited on; say in the consideration note that it did not read the head${NC}"
    else
      echo -e "   ${RED}✗ CodeRabbit is still reviewing this head — wait for it (about nine minutes from the push), then read it${NC}"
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
