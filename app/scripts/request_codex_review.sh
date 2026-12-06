#!/usr/bin/env bash
# Review a pull request with the Codex CLI on this machine — one review per head
# — and record its verdict on the PR.
#
# What it does, in order:
#   1. Checks the CLI's catalog (`codex debug models`) offers REVIEW_MODEL at
#      REVIEW_EFFORT; exits 1 naming both if it does not.
#   2. Reads the PR (open, head sha, base branch) and locks the PR's state
#      directory, $XDG_STATE_HOME/skuel/codex-review/pr-<N>/ (default
#      ~/.local/state/…), which must lie outside the repository.
#   3. Stops a review still running for an OLDER head of the same PR, and says so.
#   4. Decides by the state of <state dir>/<head>/:
#        no run              -> launch one (`--resume` launches nothing: exit 1)
#        running             -> wait for it; never a second review of one head
#        ended with verdict  -> post it (once), label it if clean
#        ended, no verdict   -> a plain run sets the attempt aside and launches
#                               again; `--resume` exits 1 with the reason
#   5. Launches the review detached (setsid), so it outlives this call: a
#      detached worktree of the fetched PR head (refused unless it is GitHub's
#      head sha), reviewed against origin/<base>, under a clean environment and a
#      read sandbox narrowed to the worktree, its git directory, the system tools
#      and the CLI itself. Before launching, the same sandbox is run once without
#      a model (`codex sandbox`) to prove it can read the worktree's history and
#      cannot see the credentials listed in DENIED_PATHS.
#   6. Prints the account's two usage windows (5-hour and weekly) before the
#      launch, from the newest session record ("last known"), and after the run,
#      from the run's own record. It never decides anything on them.
#   7. Waits up to the deadline. A run still going is exit 3 with nothing posted;
#      `--resume` keeps waiting on the same review.
#   8. Reads the verdict from the CLI's session record (ExitedReviewMode's
#      review_output), never from its prose, after checking the record names the
#      model, effort, target and sandbox this script asked for. Anything it does
#      not recognise is exit 1, naming the field or record it could not find.
#   9. Posts one comment per verdict, built from the record: a marker line
#      (`<!-- codex-cli-review head=<sha> … -->`, which the Codex Review Gate
#      reads), the findings with repository-relative paths, and on a clean
#      verdict the consideration line; then a clean verdict is labeled through
#      apply_codex_considered.sh.
#
# Usage:
#   scripts/request_codex_review.sh <pr-number> [deadline-seconds] [--resume]
# A review at reasoning `max` runs for about twenty minutes. Where one tool call
# is capped at ten (this laptop's agent harness), run `<PR#> 540`, then
# `<PR#> 540 --resume` until it ends: every call after the first waits on the
# same review.
#
# Exit codes: 0 clean (posted, labeled) | 2 findings (posted, not labeled)
#             3 still running (nothing posted) | 1 anything else: usage, a
#             refusal by the CLI (its own lines are printed), no verdict, an
#             unreadable record, the head moved, the label not confirmed green
#
# Environment: CODEX_REVIEW_MODEL / CODEX_REVIEW_EFFORT override the model and
# effort for a deliberate one-off and for the unit tests; CODEX_POLL_INTERVAL
# (seconds) is for the unit tests; XDG_STATE_HOME and CODEX_HOME are read as
# their owners define them.

set -uo pipefail

REPO="linguistic76/skuel"
REVIEW_MODEL="${CODEX_REVIEW_MODEL:-gpt-6.2-astra}"
REVIEW_EFFORT="${CODEX_REVIEW_EFFORT:-max}"
# The named permissions profile the review runs under (see review_args).
PROFILE="skuel_codex_review"
MARKER="codex-cli-review"
# GitHub refuses a comment body over 65,536 characters; the margin covers the
# note a trimmed comment carries.
COMMENT_CAP=65000

PR=""
DEADLINE=""
RESUME=0
for arg in "$@"; do
  case "$arg" in
    --resume) RESUME=1 ;;
    *)
      if [[ -z "$PR" ]]; then PR="$arg"
      elif [[ -z "$DEADLINE" ]]; then DEADLINE="$arg"
      else echo "usage: $0 <pr-number> [deadline-seconds] [--resume]" >&2; exit 1
      fi ;;
  esac
done
DEADLINE="${DEADLINE:-1200}"
POLL_INTERVAL="${CODEX_POLL_INTERVAL:-30}"
# Absolute, so every follow-up command this script PRINTS is runnable from the
# caller's cwd — the repo root and app/ both document invoking this script.
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Shell-escaped forms, for PRINTING only — a copy-pasted command must survive a
# checkout path containing whitespace. Never exec these: %q emits escapes that
# are text, not a filename. Execution sites use "$SCRIPT_DIR/..." quoted directly.
APPLY_CMD=$(printf '%q' "$SCRIPT_DIR/apply_codex_considered.sh")
SELF_CMD=$(printf '%q' "$SCRIPT_DIR/request_codex_review.sh")
STATE_ROOT="${XDG_STATE_HOME:-$HOME/.local/state}/skuel/codex-review"
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"

if [[ -z "$PR" || ! "$PR" =~ ^[0-9]+$ ]]; then
  echo "usage: $0 <pr-number> [deadline-seconds] [--resume]" >&2
  exit 1
fi
if [[ ! "$POLL_INTERVAL" =~ ^[0-9]+$ ]] || (( POLL_INTERVAL < 1 )); then
  echo "✗ CODEX_POLL_INTERVAL must be a positive integer (got: $POLL_INTERVAL)" >&2
  exit 1
fi
if [[ ! "$DEADLINE" =~ ^[0-9]+$ ]] || (( DEADLINE < POLL_INTERVAL )); then
  echo "✗ deadline must be an integer >= ${POLL_INTERVAL}s (got: $DEADLINE)" >&2
  exit 1
fi
# Both are written into TOML strings on the CLI's command line.
if [[ ! "$REVIEW_MODEL" =~ ^[A-Za-z0-9._-]+$ || ! "$REVIEW_EFFORT" =~ ^[a-z]+$ ]]; then
  echo "✗ model or effort is not a plain name (model: $REVIEW_MODEL, effort: $REVIEW_EFFORT)" >&2
  exit 1
fi

# The CLI runs under a clean environment: the caller's shell may hold secrets
# (a direnv-loaded .env, for one), and the reviewer's commands inherit what the
# CLI inherits. auth stays where the CLI keeps it (CODEX_HOME, or ~/.codex).
CODEX_ENV=(env -i "HOME=$HOME" "PATH=$PATH" "LANG=${LANG:-C.UTF-8}"
           "USER=${USER:-}" "LOGNAME=${LOGNAME:-${USER:-}}" "SHELL=${SHELL:-/bin/bash}")
[[ -n "${CODEX_HOME:-}" ]] && CODEX_ENV+=("CODEX_HOME=$CODEX_HOME")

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

# --- preflight -------------------------------------------------------------

check_tools() {
  local tool missing=()
  for tool in codex gh git jq flock setsid realpath; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  (( ${#missing[@]} == 0 )) && return 0
  echo "✗ not on PATH: ${missing[*]}" >&2
  return 1
}

# The model must be in the catalog the signed-in account is served, at the
# effort this script asks for. The catalog is the CLI's own answer, not a list
# kept here.
check_catalog() {
  local models
  if ! models=$("${CODEX_ENV[@]}" codex debug models 2>/dev/null) || [[ -z "$models" ]]; then
    echo "✗ could not read the CLI's model catalog (codex debug models)" >&2
    return 1
  fi
  if ! jq -e --arg m "$REVIEW_MODEL" '.models[] | select(.slug == $m)' <<<"$models" >/dev/null 2>&1; then
    echo "✗ the CLI's catalog offers no model $REVIEW_MODEL — read it: codex debug models" >&2
    return 1
  fi
  if ! jq -e --arg m "$REVIEW_MODEL" --arg e "$REVIEW_EFFORT" \
      '.models[] | select(.slug == $m) | .supported_reasoning_levels[] | select(.effort == $e)' \
      <<<"$models" >/dev/null 2>&1; then
    echo "✗ $REVIEW_MODEL does not offer reasoning effort $REVIEW_EFFORT — read it: codex debug models" >&2
    return 1
  fi
}

# Sets HEAD (40-hex) and BASE from GitHub; refuses a PR that is not open.
read_pr() {
  local row state
  row=$(gh_retry api "repos/$REPO/pulls/$PR" --jq '[.state, .head.sha, .base.ref] | @tsv') \
    || { echo "✗ could not read PR #$PR" >&2; return 1; }
  IFS=$'\t' read -r state HEAD BASE <<<"$row"
  if [[ "$state" != "open" ]]; then
    echo "✗ PR #$PR is ${state:-unreadable}, not open" >&2
    return 1
  fi
  if [[ ! "$HEAD" =~ ^[0-9a-f]{40}$ || ! "$BASE" =~ ^[A-Za-z0-9._/-]+$ ]]; then
    echo "✗ PR #$PR: unreadable head sha or base branch (${HEAD:-?} / ${BASE:-?})" >&2
    return 1
  fi
}

# The worktree, its logs and the verdict live outside the repository: nothing
# the review leaves behind can be committed, and the reviewer's sandbox reads
# the worktree without reading the repository's working tree.
check_state_root() {
  local root state
  root=$(realpath -m "$REPO_ROOT") && state=$(realpath -m "$STATE_ROOT") || return 1
  if [[ "$state/" == "$root/"* ]]; then
    echo "✗ the state directory $STATE_ROOT is inside the repository $REPO_ROOT" >&2
    return 1
  fi
}

# --- the run directory -----------------------------------------------------

# A run is ours if its pid is alive AND its command line names its directory
# (a recycled pid names something else).
run_alive() {
  local pid="$1" dir="$2" cmd
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null || return 1
  cmd=$( { tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null ) || return 1
  [[ "$cmd" == *skuel-codex-review* && "$cmd" == *"$dir"* ]]
}

# absent | running | ended
run_state() {
  local dir="$1" pid=""
  [[ -d "$dir" ]] || { echo absent; return 0; }
  [[ -f "$dir/exit" ]] && { echo ended; return 0; }
  [[ -f "$dir/run.pid" ]] && pid=$(<"$dir/run.pid")
  if run_alive "$pid" "$dir"; then echo running; else echo ended; fi
}

remove_tree() {
  local tree="$1"
  if [[ -e "$tree" ]]; then
    git -C "$REPO_ROOT" worktree remove --force "$tree" >/dev/null 2>&1 || rm -rf -- "$tree"
  fi
  git -C "$REPO_ROOT" worktree prune >/dev/null 2>&1 || true
}

# A run for an older head reviews code that is no longer the PR: stop it.
stop_older_runs() {
  local dir sha pid
  for dir in "$STATE_ROOT/pr-$PR"/*/; do
    dir=${dir%/}
    sha=${dir##*/}
    [[ "$sha" =~ ^[0-9a-f]{40}$ && "$sha" != "$HEAD" ]] || continue
    if [[ "$(run_state "$dir")" != running ]]; then
      [[ -e "$dir/tree" ]] && remove_tree "$dir/tree"
      continue
    fi
    pid=$(<"$dir/run.pid")
    kill -TERM -- "-$pid" 2>/dev/null
    for _ in $(seq 1 20); do run_alive "$pid" "$dir" || break; sleep 0.5; done
    run_alive "$pid" "$dir" && kill -KILL -- "-$pid" 2>/dev/null
    date -u +%Y-%m-%dT%H:%M:%SZ > "$dir/stopped"
    remove_tree "$dir/tree"
    echo "■ stopped the review of an older head ${sha:0:10} (session $pid): the PR's head is now ${HEAD:0:10}"
  done
}

# Prepares a detached worktree of the PR head; refuses unless it is GitHub's.
prepare_tree() {
  local fetched
  remove_tree "$TREE"
  if ! git -C "$REPO_ROOT" fetch --quiet origin "+refs/heads/$BASE:refs/remotes/origin/$BASE"; then
    echo "✗ could not fetch the base branch $BASE" >&2
    return 1
  fi
  if ! git -C "$REPO_ROOT" fetch --quiet origin "refs/pull/$PR/head"; then
    echo "✗ could not fetch refs/pull/$PR/head" >&2
    return 1
  fi
  fetched=$(git -C "$REPO_ROOT" rev-parse FETCH_HEAD 2>/dev/null)
  if [[ "$fetched" != "$HEAD" ]]; then
    echo "✗ the fetched head ${fetched:0:10} is not GitHub's head ${HEAD:0:10} — not reviewing" >&2
    return 1
  fi
  if ! git -C "$REPO_ROOT" worktree add --quiet --detach "$TREE" "$HEAD" >/dev/null 2>&1; then
    echo "✗ could not add a worktree at $TREE" >&2
    return 1
  fi
  if [[ "$(git -C "$TREE" rev-parse HEAD 2>/dev/null)" != "$HEAD" ]]; then
    echo "✗ the worktree's HEAD is not ${HEAD:0:10}" >&2
    remove_tree "$TREE"
    return 1
  fi
}

# --- the review's arguments and sandbox --------------------------------------

# Paths the reviewer's commands must not see; the pre-launch check fails on any.
denied_paths() {
  DENIED_PATHS=("$CODEX_DIR/auth.json" "$HOME/.ssh" "$HOME/.gnupg" "$HOME/.config/gh"
                "$HOME/.local/share/keyrings" "$HOME/.git-credentials"
                "$REPO_ROOT/app/.env" "$REPO_ROOT/app")
}

toml_safe() {
  [[ "$1" != *'"'* && "$1" != *\\* && "$1" =~ ^/[[:print:]]+$ ]]
}

# The npm install of the CLI ships the sandbox launcher and its own rg, so the
# reviewer may read that package (the CLI itself adds read on its own helper
# under $CODEX_HOME/tmp).
codex_package_root() {
  local entry
  entry=$(readlink -f "$(command -v codex)") || return 1
  [[ "${entry##*/}" == "codex.js" ]] || return 1
  dirname "$(dirname "$entry")"
}

# Sets MODEL_ARGS and SANDBOX_ARGS. The permissions profile denies the whole
# file system, then grants read on: the platform's tool paths (:minimal), the
# session's workspace root (the worktree), the repository's git directory (the
# worktree's objects and refs) and the CLI's package. `default_permissions` is
# how a profile is selected; `sandbox_mode` would override it, so it is never
# passed. The tool calls inherit only the core variables.
review_args() {
  local gitdir pkg fs
  gitdir=$(git -C "$TREE" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || {
    echo "✗ cannot resolve the worktree's git directory" >&2; return 1; }
  toml_safe "$gitdir" || { echo "✗ unusable git directory path: $gitdir" >&2; return 1; }
  fs="\":root\"=\"deny\", \":minimal\"=\"read\", \":workspace_roots\"={\".\"=\"read\"}, \"$gitdir\"=\"read\""
  if pkg=$(codex_package_root) && toml_safe "$pkg"; then
    fs+=", \"$pkg\"=\"read\""
  fi
  MODEL_ARGS=(-c "model=\"$REVIEW_MODEL\"" -c "review_model=\"$REVIEW_MODEL\""
              -c "model_reasoning_effort=\"$REVIEW_EFFORT\"")
  SANDBOX_ARGS=(-c "default_permissions=\"$PROFILE\""
                -c "permissions.$PROFILE.filesystem={$fs}"
                -c 'shell_environment_policy.inherit="core"')
}

# Runs the review's sandbox once without a model: it must read the worktree's
# history (a control: an empty answer is not a pass) and see none of the
# denied paths.
check_sandbox() {
  local out rc head_seen seen
  # shellcheck disable=SC2016  # the inner script expands its own arguments
  out=$("${CODEX_ENV[@]}" codex sandbox -P "$PROFILE" -C "$TREE" "${SANDBOX_ARGS[@]}" -- \
        sh -c 'git rev-parse HEAD 2>/dev/null || echo unreadable
               for p in "$@"; do [ -e "$p" ] && printf "SEEN %s\n" "$p"; done; exit 0' \
        check "${DENIED_PATHS[@]}" 2>"$DIR/sandbox-check.err")
  rc=$?
  if (( rc != 0 )); then
    echo "✗ the review sandbox could not be checked (codex sandbox exited $rc):" >&2
    tail -n 5 "$DIR/sandbox-check.err" >&2
    return 1
  fi
  head_seen=$(head -n 1 <<<"$out")
  if [[ "$head_seen" != "$HEAD" ]]; then
    echo "✗ the review sandbox cannot read the worktree's history (it answered: ${head_seen:-nothing})" >&2
    return 1
  fi
  seen=$(grep '^SEEN ' <<<"$out")
  if [[ -n "$seen" ]]; then
    echo "✗ the review sandbox can see what it must not — not launching:" >&2
    printf '%s\n' "$seen" >&2
    return 1
  fi
}

# --- usage windows -----------------------------------------------------------

# Prints the two windows from the newest rate_limits record in the given files.
print_windows() {
  local label="$1" line
  shift
  line=$(grep -h -F '"rate_limits":{' "$@" 2>/dev/null | tail -n 1)
  if [[ -z "$line" ]]; then
    echo "  usage ($label): no record"
    return 0
  fi
  jq -r --arg label "$label" '
    def win(w): "\(w.used_percent)% used, resets \(w.resets_at | todate)";
    .timestamp as $t | .payload.rate_limits
    | "  usage (\($label), recorded \($t)): 5-hour window \(win(.primary)); weekly \(win(.secondary))"' \
    <<<"$line" 2>/dev/null || echo "  usage ($label): record unreadable"
}

print_last_known_windows() {
  local f
  while IFS= read -r f; do
    if grep -q -F '"rate_limits":{' "$f" 2>/dev/null; then
      print_windows "last known" "$f"
      return 0
    fi
  done < <(find "$CODEX_DIR/sessions" -name 'rollout-*.jsonl' -printf '%T@ %p\n' 2>/dev/null \
             | sort -rn | head -n 30 | cut -d' ' -f2-)
  echo "  usage (last known): no record under $CODEX_DIR/sessions"
}

# --- launch and wait ---------------------------------------------------------

launch() {
  mkdir -p "$DIR" || return 1
  date -u +%Y-%m-%dT%H:%M:%SZ > "$DIR/started"
  prepare_tree || return 1
  denied_paths
  review_args || { remove_tree "$TREE"; return 1; }
  check_sandbox || { remove_tree "$TREE"; return 1; }
  print_last_known_windows
  # shellcheck disable=SC2016  # the wrapper expands its own arguments
  setsid bash -c '
    dir=$1 tree=$2
    shift 2
    echo $$ > "$dir/run.pid.tmp" && mv "$dir/run.pid.tmp" "$dir/run.pid"
    cd "$tree" || { echo 1 > "$dir/exit"; exit 1; }
    "$@" < /dev/null > "$dir/events.jsonl" 2> "$dir/stderr.log"
    echo $? > "$dir/exit.tmp" && mv "$dir/exit.tmp" "$dir/exit"
  ' skuel-codex-review "$DIR" "$TREE" "${CODEX_ENV[@]}" codex exec review \
    --base "origin/$BASE" "${MODEL_ARGS[@]}" "${SANDBOX_ARGS[@]}" \
    --json -o "$DIR/last-message.md" < /dev/null > /dev/null 2>&1 &
  for _ in $(seq 1 200); do
    [[ -s "$DIR/run.pid" ]] && break
    sleep 0.05
  done
  if [[ ! -s "$DIR/run.pid" ]]; then
    echo "✗ the review did not start (no run.pid in $DIR)" >&2
    return 1
  fi
  echo "▶ review of ${HEAD:0:10} against origin/$BASE launched (session $(<"$DIR/run.pid"), $REVIEW_MODEL, reasoning $REVIEW_EFFORT)"
  echo "  logs: $DIR"
}

# Returns 0 when the run has ended, 3 when it is still running at the deadline.
# The first second is polled finely: a run the CLI refuses ends at once.
wait_for_end() {
  local elapsed=1 quick
  for quick in 0.05 0.1 0.15 0.2 0.5; do
    [[ "$(run_state "$DIR")" == running ]] || return 0
    sleep "$quick"
  done
  while [[ "$(run_state "$DIR")" == running ]]; do
    (( elapsed >= DEADLINE )) && return 3
    sleep "$POLL_INTERVAL"
    elapsed=$(( elapsed + POLL_INTERVAL ))
    echo "  … ${elapsed}s / ${DEADLINE}s" >&2
  done
  return 0
}

# --- the verdict -------------------------------------------------------------

no_verdict() {
  echo "✗ no verdict for ${HEAD:0:10}: $*" >&2
  return 1
}

# The first record of one type from a JSONL file, compact; empty when absent.
first_record() {
  jq -c "$2" "$1" 2>/dev/null | head -n 1
}

# Reads the run's verdict and writes verdict.json; fails closed, naming what it
# could not find. Sets PARENT_RECORD and CHILD_RECORD for the usage print.
classify() {
  local rc thread parents children settings reviewer target output explanation
  PARENT_RECORD="" CHILD_RECORD=""
  [[ -f "$DIR/exit" ]] || { no_verdict "the run ended without an exit status ($DIR/exit) — killed, or the machine restarted"; return 1; }
  rc=$(<"$DIR/exit")
  if [[ "$rc" != 0 ]]; then
    no_verdict "codex exited $rc. Its own last lines:"
    tail -n 8 "$DIR/stderr.log" >&2 2>/dev/null
    jq -r 'if .type == "error" then .message elif .type == "turn.failed" then .error.message else empty end' \
      "$DIR/events.jsonl" 2>/dev/null | tail -n 4 >&2
    return 1
  fi
  [[ -s "$DIR/events.jsonl" ]] || { no_verdict "events.jsonl is empty"; return 1; }
  thread=$(first_record "$DIR/events.jsonl" 'select(.type == "thread.started") | .thread_id' | tr -d '"')
  [[ "$thread" =~ ^[0-9a-f-]{36}$ ]] || { no_verdict "events.jsonl: no thread.started event with a thread_id"; return 1; }
  if [[ -n "$(first_record "$DIR/events.jsonl" 'select(.type == "turn.failed")')" ]]; then
    no_verdict "events.jsonl: turn.failed: $(first_record "$DIR/events.jsonl" 'select(.type == "turn.failed") | .error.message')"
    return 1
  fi
  if [[ -n "$(first_record "$DIR/events.jsonl" 'select(.type == "error")')" ]]; then
    no_verdict "events.jsonl: error: $(first_record "$DIR/events.jsonl" 'select(.type == "error") | .message')"
    return 1
  fi
  [[ -n "$(first_record "$DIR/events.jsonl" 'select(.type == "turn.completed")')" ]] \
    || { no_verdict "events.jsonl: no turn.completed event"; return 1; }

  mapfile -t parents < <(find "$CODEX_DIR/sessions" -name "rollout-*-$thread.jsonl" 2>/dev/null)
  (( ${#parents[@]} == 1 )) \
    || { no_verdict "session record: expected one rollout-*-$thread.jsonl under $CODEX_DIR/sessions, found ${#parents[@]}"; return 1; }
  PARENT_RECORD=${parents[0]}
  mapfile -t children < <(find "$CODEX_DIR/sessions" -name 'rollout-*.jsonl' -newer "$DIR/started" \
    -exec grep -l -F "\"parent_thread_id\":\"$thread\"" {} + 2>/dev/null)
  (( ${#children[@]} == 1 )) \
    || { no_verdict "session record: expected one review sub-agent record (parent_thread_id $thread), found ${#children[@]}"; return 1; }
  CHILD_RECORD=${children[0]}

  settings=$(first_record "$PARENT_RECORD" 'select(.type == "event_msg" and .payload.type == "thread_settings_applied") | .payload.thread_settings')
  [[ -n "$settings" ]] || { no_verdict "session record: no thread_settings_applied event"; return 1; }
  jq -e --arg m "$REVIEW_MODEL" '.model == $m' <<<"$settings" >/dev/null \
    || { no_verdict "session record: thread_settings.model is $(jq -c .model <<<"$settings"), not $REVIEW_MODEL"; return 1; }
  jq -e --arg e "$REVIEW_EFFORT" '.reasoning_effort == $e' <<<"$settings" >/dev/null \
    || { no_verdict "session record: thread_settings.reasoning_effort is $(jq -c .reasoning_effort <<<"$settings"), not $REVIEW_EFFORT"; return 1; }
  jq -e --arg t "$TREE" '.cwd == $t' <<<"$settings" >/dev/null \
    || { no_verdict "session record: thread_settings.cwd is $(jq -c .cwd <<<"$settings"), not the worktree"; return 1; }

  reviewer=$(first_record "$CHILD_RECORD" 'select(.type == "turn_context") | .payload')
  [[ -n "$reviewer" ]] || { no_verdict "review sub-agent record: no turn_context"; return 1; }
  jq -e --arg m "$REVIEW_MODEL" --arg e "$REVIEW_EFFORT" '.model == $m and .effort == $e' <<<"$reviewer" >/dev/null \
    || { no_verdict "review sub-agent record: turn_context model/effort is $(jq -c '[.model, .effort]' <<<"$reviewer"), not [$REVIEW_MODEL, $REVIEW_EFFORT]"; return 1; }
  jq -e --arg p "$PROFILE" '.active_permission_profile.id == $p' <<<"$reviewer" >/dev/null \
    || { no_verdict "review sub-agent record: turn_context.active_permission_profile.id is $(jq -c .active_permission_profile.id <<<"$reviewer"), not $PROFILE"; return 1; }
  jq -e '[.permission_profile.file_system.entries[]? | select(.path.type == "special" and .path.value.kind == "root")]
         | length > 0 and all(.access == "deny")' <<<"$reviewer" >/dev/null \
    || { no_verdict "review sub-agent record: turn_context.permission_profile does not deny the file-system root"; return 1; }

  target=$(first_record "$PARENT_RECORD" 'select(.type == "event_msg" and .payload.item.type? == "EnteredReviewMode") | .payload.item.target')
  [[ -n "$target" ]] || { no_verdict "session record: no EnteredReviewMode item"; return 1; }
  jq -e --arg b "origin/$BASE" '.type == "baseBranch" and .branch == $b' <<<"$target" >/dev/null \
    || { no_verdict "session record: EnteredReviewMode.target is $target, not the base branch origin/$BASE"; return 1; }

  output=$(first_record "$PARENT_RECORD" 'select(.type == "event_msg" and .payload.item.type? == "ExitedReviewMode") | .payload.item.review_output')
  [[ -n "$output" ]] || { no_verdict "session record: no ExitedReviewMode item"; return 1; }
  jq -e 'type == "object"' <<<"$output" >/dev/null \
    || { no_verdict "session record: ExitedReviewMode.review_output is $output"; return 1; }
  jq -e '.overall_correctness == "patch is correct" or .overall_correctness == "patch is incorrect"' <<<"$output" >/dev/null \
    || { no_verdict "session record: review_output.overall_correctness is $(jq -c .overall_correctness <<<"$output")"; return 1; }
  jq -e '(.findings | type == "array") and all(.findings[]; (.title | type == "string") and (.body | type == "string"))' <<<"$output" >/dev/null \
    || { no_verdict "session record: review_output.findings is not a list of findings with a title and a body"; return 1; }
  explanation=$(jq -r '.overall_explanation // empty' <<<"$output")
  [[ -n "$explanation" ]] || { no_verdict "session record: review_output.overall_explanation is empty"; return 1; }
  if [[ ! -f "$DIR/last-message.md" ]] || ! grep -q -F -- "$(head -n 1 <<<"$explanation")" "$DIR/last-message.md"; then
    no_verdict "last-message.md does not carry the recorded overall_explanation (the text and the record disagree)"
    return 1
  fi

  jq --arg head "$HEAD" --arg base "origin/$BASE" --arg model "$REVIEW_MODEL" --arg effort "$REVIEW_EFFORT" \
     --arg thread "$thread" --arg tree "$TREE" \
     '{head: $head, base: $base, model: $model, effort: $effort, thread: $thread, tree: $tree, review_output: .}' \
     <<<"$output" > "$DIR/verdict.json"
}

# clean | findings — clean is a correct patch with no findings at all.
verdict_kind() {
  if jq -e '.review_output.overall_correctness == "patch is correct" and (.review_output.findings | length) == 0' \
       "$DIR/verdict.json" >/dev/null; then
    echo clean
  else
    echo findings
  fi
}

# Writes comment.md from verdict.json: repository-relative paths, no home
# directory, no email address, no token, and no live @-mention (a zero-width
# space follows each `@`, so the text quotes `@codex` or a login without
# summoning the hosted reviewer or notifying anyone); trimmed to COMMENT_CAP.
render_comment() {
  jq -r --arg home "$HOME" --argjson cap "$COMMENT_CAP" --arg marker "$MARKER" '
    .tree as $tree |
    def scrub: split($tree + "/") | join("") | split($tree) | join(".")
      | split($home + "/") | join("~/") | split($home) | join("~")
      | gsub("[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)*\\.[A-Za-z]{2,}"; "<email>")
      | gsub("(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,})"; "<token>")
      | gsub("@(?<c>[A-Za-z0-9_-])"; "@\u200b\(.c)");
    def where: (.code_location.absolute_file_path // "") as $p
      | (if $p == "" then "(no location)"
         elif ($p | startswith($tree + "/")) then $p[($tree | length) + 1:]
         else "(outside the repository) " + ($p | split("/") | last) end) as $rel
      | (.code_location.line_range // null) as $r
      | ($rel | scrub) + (if $r == null then "" elif $r.start == $r.end then ":\($r.start)" else ":\($r.start)-\($r.end)" end);
    def conf: if .confidence_score == null then "" else " (confidence \(.confidence_score))" end;
    .review_output as $o | ($o.findings | length) as $n
    | (if $o.overall_correctness == "patch is correct" and $n == 0 then "clean" else "findings" end) as $kind
    | ("<!-- \($marker) head=\(.head) model=\(.model) effort=\(.effort) verdict=\($kind) findings=\($n) -->\n"
      + (if $kind == "clean" then "**Codex review:** clean" else "**Codex review:** \($n) finding" + (if $n == 1 then "" else "s" end) end)
      + " — `\(.model)`, reasoning `\(.effort)`, head `\(.head[0:10])` against `\(.base)`. Overall: \($o.overall_correctness)"
      + (if $o.overall_confidence_score == null then "" else " (confidence \($o.overall_confidence_score))" end) + ".\n\n"
      + ($o.overall_explanation | scrub | split("\n") | map("> " + .) | join("\n")) + "\n") as $head
    | [ $o.findings | to_entries[] | .key as $i | .value
        | "\n\($i + 1). **\(.title | scrub)** — `\(where)`\(conf)\n\n"
          + (.body | scrub | split("\n") | map(if . == "" then "" else "   " + . end) | join("\n")) + "\n" ] as $full
    | [ $o.findings | to_entries[] | .key as $i | .value
        | "\n\($i + 1). **\(.title | scrub)** — `\(where)`\(conf)\n" ] as $short
    | (if $kind == "clean" then "\n**Codex consideration:** clean verdict — no findings to accept or reject.\n" else "" end) as $tail
    | reduce range(0; $n) as $i ({items: "", omitted: 0};
        (($short[$i + 1:] | map(length) | add) // 0) as $rest
        | if ($head | length) + (.items | length) + ($full[$i] | length) + $rest + ($tail | length) + 300 <= $cap
          then .items += $full[$i] else .items += $short[$i] | .omitted += 1 end)
    | $head + .items
      + (if .omitted > 0 then "\n_\(.omitted) finding bodies are left out to fit the comment limit; the whole verdict is `verdict.json` in this review'"'"'s state directory on the reviewing machine._\n" else "" end)
      + $tail
    | .[0:$cap]' "$DIR/verdict.json" > "$DIR/comment.md"
}

# Posts comment.md once: a comment by this account already naming this head's
# marker is the same verdict (a crash between posting and recording it).
post_comment() {
  local login existing url
  login=$(gh_retry api user --jq .login) && [[ -n "$login" ]] \
    || { echo "✗ could not read the authenticated login" >&2; return 1; }
  existing=$(gh_retry api --paginate "repos/$REPO/issues/$PR/comments?per_page=100" \
    --jq ".[] | select(.user.login == \"$login\") | select(.body | contains(\"<!-- $MARKER head=$HEAD \")) | .html_url") \
    || { echo "✗ could not read the PR's comments" >&2; return 1; }
  existing=$(sed '/^$/d' <<<"$existing" | head -n 1)
  if [[ -n "$existing" ]]; then
    echo "✓ verdict already on the PR: $existing"
    printf '%s\n' "$existing" > "$DIR/comment.url"
    return 0
  fi
  jq -n --rawfile body "$DIR/comment.md" '{body: $body}' > "$DIR/comment.json" || return 1
  url=$(gh_retry api --method POST "repos/$REPO/issues/$PR/comments" --input "$DIR/comment.json" --jq .html_url) \
    || { echo "✗ could not post the verdict comment; re-run to post it" >&2; return 1; }
  printf '%s\n' "$url" > "$DIR/comment.url"
  echo "✓ verdict posted: $url"
}

# The label IS the gate's unblock signal. Delegate to the race-safe applier,
# which drains in-flight gate runs and confirms the gate status goes green.
apply_label() {
  if "$SCRIPT_DIR/apply_codex_considered.sh" "$PR"; then
    return 0
  fi
  echo "✗ codex-considered NOT confirmed green — re-run when ready:" >&2
  echo "  $APPLY_CMD $PR" >&2
  return 1
}

# Reads an ended run once (its worktree has done its work either way) and
# prints the windows from its own record. Returns classify's answer.
read_ended_run() {
  local rc
  classify; rc=$?
  remove_tree "$TREE"
  [[ -n "${CHILD_RECORD:-}" ]] && print_windows "after this review" "$CHILD_RECORD"
  return "$rc"
}

# Everything above is definitions. Sourcing the file stops here, so the
# functions can be exercised without running the flow. Executed directly, the
# flow below runs as normal.
[[ "${BASH_SOURCE[0]}" != "$0" ]] && return 0

check_tools || exit 1
acquire_token || { echo "✗ could not read gh auth token" >&2; exit 1; }
check_catalog || exit 1
read_pr || exit 1
REPO_ROOT=$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null) \
  || { echo "✗ $SCRIPT_DIR is not in a git repository" >&2; exit 1; }
check_state_root || exit 1
DIR="$STATE_ROOT/pr-$PR/$HEAD"
TREE="$DIR/tree"
mkdir -p "$STATE_ROOT/pr-$PR" || exit 1

exec 9>"$STATE_ROOT/pr-$PR/.lock"
flock -w 60 9 || { echo "✗ another run of this script holds $STATE_ROOT/pr-$PR/.lock" >&2; exit 1; }
stop_older_runs
STATE=$(run_state "$DIR")
if [[ "$STATE" == ended && ! -f "$DIR/verdict.json" ]] && ! read_ended_run; then
  if (( RESUME )); then
    echo "  --resume launches nothing: run without --resume to review ${HEAD:0:10} again" >&2
    exit 1
  fi
  aside="$DIR.failed-$(date -u +%Y%m%dT%H%M%SZ)"
  mv "$DIR" "$aside" || exit 1
  echo "▶ the last attempt for ${HEAD:0:10} left no verdict; it is kept at $aside — reviewing again"
  STATE=absent
fi
case "$STATE" in
  absent)
    if (( RESUME )); then
      echo "✗ no review of ${HEAD:0:10} to resume — run without --resume to start one" >&2
      exit 1
    fi
    launch || exit 1
    ;;
  running)
    echo "▶ the review of ${HEAD:0:10} is running (session $(<"$DIR/run.pid"), started $(<"$DIR/started")) — waiting on it, no second review"
    ;;
esac
flock -u 9

if [[ ! -f "$DIR/verdict.json" ]]; then
  wait_for_end
  if (( $? == 3 )); then
    echo "▶ the review of ${HEAD:0:10} is still running after ${DEADLINE}s; nothing is posted."
    echo "  Keep waiting on the same review: $SELF_CMD $PR $DEADLINE --resume"
    exit 3
  fi
  flock -w 60 9 || { echo "✗ another run of this script holds $STATE_ROOT/pr-$PR/.lock" >&2; exit 1; }
  if [[ ! -f "$DIR/verdict.json" ]] && ! read_ended_run; then
    echo "  Run without --resume to review ${HEAD:0:10} again." >&2
    exit 1
  fi
fi

KIND=$(verdict_kind)
render_comment || { echo "✗ could not render the verdict comment" >&2; exit 1; }
CURRENT=$(gh_retry api "repos/$REPO/pulls/$PR" --jq .head.sha) || CURRENT=""
post_comment || exit 1
if [[ "$CURRENT" != "$HEAD" ]]; then
  echo "✗ the PR's head moved to ${CURRENT:0:10} while ${HEAD:0:10} was reviewed: the verdict is" >&2
  echo "  on the PR for ${HEAD:0:10}; nothing is labeled. Run again for the new head." >&2
  exit 1
fi
if [[ "$KIND" == clean ]]; then
  apply_label || exit 1
  exit 0
fi
echo "→ Codex returned findings (posted above). READ them; address each or answer it"
echo "  in a PR-side accept/reject consideration note; then apply the label"
echo "  deliberately (race-safe): $APPLY_CMD $PR"
sed -n '2,$p' "$DIR/comment.md"
exit 2
