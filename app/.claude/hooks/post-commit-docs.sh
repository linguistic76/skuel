#!/bin/bash
#
# Claude Code PostToolUse Hook: Documentation Staleness Detection
#
# Fires after any Bash command that invokes `git commit` — including compound
# chains like `git add ... && git commit ...`. Filtering, recency bounds, and
# commit-sha deduplication live here; commit analysis and formatting delegate to
# `scripts/post_commit_docs_check.py` (shared with Antigravity and `./dev docs-check`).
#
# See: /docs/tools/AUTOMATIC_DOCS_CHECK.md
#

set -euo pipefail

# Read JSON from stdin
INPUT=$(cat)

# Filter by the actual command that ran — the parent matcher fires on every Bash
# call, so short-circuit here for non-commit commands.
TOOL_COMMAND=$(python3 -c "
import json, sys
try:
    data = json.loads(sys.argv[1])
    cmd = data.get('tool_input', {}).get('command', '')
    print(cmd if isinstance(cmd, str) else '')
except Exception:
    print('')
" "$INPUT" 2>/dev/null || echo "")

COMMIT_RE='(^|[;&|[:space:]])git[[:space:]]+commit'
if [[ ! "$TOOL_COMMAND" =~ $COMMIT_RE ]]; then
    echo '{}'
    exit 0
fi

# Check if the commit succeeded by looking at tool_response
TOOL_RESPONSE=$(python3 -c "
import json, sys
try:
    data = json.loads(sys.argv[1])
    resp = data.get('tool_response', '')
    print(resp if isinstance(resp, str) else json.dumps(resp))
except Exception:
    print('')
" "$INPUT" 2>/dev/null || echo "")

if [[ "$TOOL_RESPONSE" == *"nothing to commit"* ]] || [[ "$TOOL_RESPONSE" == *"no changes added"* ]]; then
    echo '{}'
    exit 0
fi

# Positive marker: a successful git commit prints its stats summary
# ("N file(s) changed, ..."). When absent (piped or --quiet commits), fall back
# to the longer recency bound while commit-sha deduplication prevents repeats.
COMMIT_MARKER_RE='[0-9]+ files? changed'
MARKER_PRESENT=1
if [[ ! "$TOOL_RESPONSE" =~ $COMMIT_MARKER_RE ]]; then
    MARKER_PRESENT=0
fi

PROJECT_ROOT=$(git rev-parse --show-toplevel 2>/dev/null)/app
if [[ ! -d "$PROJECT_ROOT" ]]; then
    echo '{}'
    exit 0
fi

# Commit-identity dedupe: each HEAD sha is checked at most once (persists per-worktree).
HEAD_SHA=$(git -C "$PROJECT_ROOT" rev-parse HEAD 2>/dev/null || echo "")
if [[ -z "$HEAD_SHA" ]]; then
    echo '{}'
    exit 0
fi
GIT_DIR=$(git -C "$PROJECT_ROOT" rev-parse --absolute-git-dir 2>/dev/null || echo "")
STATE_FILE="$GIT_DIR/skuel-docs-check-last"
LAST_CHECKED=""
if [[ -n "$GIT_DIR" && -f "$STATE_FILE" ]]; then
    LAST_CHECKED=$(cat "$STATE_FILE" 2>/dev/null || echo "")
fi
if [[ "$HEAD_SHA" == "$LAST_CHECKED" ]]; then
    echo '{}'
    exit 0
fi

# Recency sanity bound against non-commit commands mentioning "git commit".
MAX_AGE_S="${SKUEL_DOCS_CHECK_MAX_AGE_S:-300}"
FALLBACK_AGE_S="${SKUEL_DOCS_CHECK_FALLBACK_AGE_S:-1800}"
HEAD_TS=$(git -C "$PROJECT_ROOT" log -1 --format=%ct 2>/dev/null || echo 0)
HEAD_AGE=$(( $(date +%s) - HEAD_TS ))
if (( MARKER_PRESENT )); then
    if (( HEAD_AGE > MAX_AGE_S )); then
        echo '{}'
        exit 0
    fi
elif (( HEAD_AGE > FALLBACK_AGE_S )); then
    echo '{}'
    exit 0
fi

# Passed all gates — mark this commit checked before delegating analysis.
if [[ -n "$GIT_DIR" ]]; then
    echo "$HEAD_SHA" > "$STATE_FILE" 2>/dev/null || true
fi

PY="$PROJECT_ROOT/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
    PY="python3"
fi

exec "$PY" "$PROJECT_ROOT/scripts/post_commit_docs_check.py" --format claude-hook --rev "$HEAD_SHA"
