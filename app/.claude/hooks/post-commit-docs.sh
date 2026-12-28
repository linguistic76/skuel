#!/bin/bash
#
# Claude Code PostToolUse hook on Bash: name the docs a commit may have made stale.
#
# It runs after every Bash call. One whose record nowhere mentions a commit stops here, before
# Python starts. For the rest, scripts/post_commit_docs_check.py reads the command, asks git
# whether a commit was made in this worktree, and reports each one once.
#
# See: /docs/tools/AUTOMATIC_DOCS_CHECK.md
#

set -euo pipefail

CALL=$(cat)
APP="$(git rev-parse --show-toplevel 2>/dev/null || true)/app"
CHECK="$APP/scripts/post_commit_docs_check.py"
if [[ "$CALL" != *commit* || ! -f "$CHECK" ]]; then
    echo '{}'
    exit 0
fi

PY="$APP/.venv/bin/python"
[[ -x "$PY" ]] || PY=python3
exec "$PY" "$CHECK" --hook claude <<<"$CALL"
