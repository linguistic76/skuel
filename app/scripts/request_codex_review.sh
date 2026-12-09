#!/usr/bin/env bash
# Review a pull request with the Codex CLI on this machine — one review per head
# — and record its verdict on the PR.
#
# What it does, in order:
#   1. Makes the PR's state directory, $XDG_STATE_HOME/skuel/codex-review/pr-<N>/
#      (default ~/.local/state/…), which must lie outside the repository, owner
#      only (the review's raw record and any withheld comment live there); locks
#      it, and reads under the lock the PR (open, head sha, base branch) and
#      GitHub's merge base of the two, where the PR's diff starts.
#   2. Stops a review still running for an OLDER head of the same PR, and says so.
#   3. Decides by the state of <state dir>/<head>/:
#        no run              -> launch one (`--resume` launches nothing: exit 1)
#        running             -> wait for it; never a second review of one head
#        ended with verdict  -> post it (once), label it if clean
#        ended, no verdict   -> exit 1 with the reason (a usage limit is one:
#                               the refusal is read before a review is tried
#                               again, and AGENTS.md says which reviewer stands
#                               in); once that has been reported, a plain run
#                               sets the attempt aside and launches again
#      A refusal before the launch (the fetch, the merge base, the sandbox
#      check) is printed and leaves no attempt: nothing ran, so the next plain
#      run launches and `--resume` has nothing to wait on.
#      An attempt made against another base branch or merge base (the PR was
#      retargeted, or its base branch rewritten) is stopped if running and set
#      aside: its verdict is not this diff's.
#   4. Launches the review detached (setsid), so it outlives this call, after
#      checking the CLI's catalog (`codex debug models`) offers the requested
#      model at the requested effort. The review reads a worktree of the PR head
#      in a private bare repository in the run directory: the base branch and the
#      head are fetched into it (refused unless the head is GitHub's head sha and
#      the merge base GitHub's), and it holds only the objects those two reach.
#      The repository's own git directory (its config, its objects, its hooks, its
#      worktrees, its FETCH_HEAD) is neither written nor readable by the reviewer;
#      the checkout runs under no git configuration but the private repository's
#      own, and no git hook runs. The CLI runs under a clean environment whose
#      PATH holds only absolute entries, without the user's CLI configuration or
#      rules, with connected apps off, in a read sandbox narrowed to the
#      worktree, the private repository, the system tools and the CLI itself.
#      Before launching, the same sandbox is run once without a model
#      (`codex sandbox`) to prove it can read the worktree's history and cannot
#      see the paths listed in DENIED_PATHS.
#   5. Prints the account's two usage windows (5-hour and weekly) before the
#      launch, from the newest session record ("last known"), and after the run,
#      from the run's own record. It never decides anything on them.
#   6. Waits up to the deadline. A run still going is exit 3 with nothing posted;
#      `--resume` keeps waiting on the same review.
#   7. Reads the verdict from the CLI's session record (ExitedReviewMode's
#      review_output), never from its prose, after checking the record names the
#      model, effort, target and sandbox the attempt was launched with, and that
#      the reviewer was offered no connected-app or MCP tool. Anything it does
#      not recognise is exit 1, naming the field or record it could not find.
#   8. Posts one comment per verdict, built from the record: a marker line
#      (`<!-- codex-cli-review head=<sha> base=<branch> merge-base=<sha> …
#      digest=<hex> -->`, which the Codex Review Gate reads), the findings with
#      repository-relative paths, and on a clean verdict the consideration line.
#      A comment the repository's secret scan reports (git-hooks/secret-scan.sh:
#      a credential's format, or a credential name assigned a value) is
#      withheld; one already posted for the head, base and merge base that says
#      something else stops the run for reconciliation. Then, if the PR still has
#      the head, base and merge base that were reviewed, a clean verdict is
#      labeled through apply_codex_considered.sh, which is told the head and base.
#
# What it defends, and what it does not. The gate asks that a verdict was
# considered, not agreed with; the script holds that the verdict was read
# from the CLI's record and is about the diff the PR holds: head, base and
# merge base are read under its lock, again after the wait and at the post,
# and the applier rereads head and base until the gate is green. It keeps
# the laptop's secrets, sign-in and connected apps from the reviewer (a
# sandbox proved before each launch), and a credential the repository's scan
# recognises out of the comment. It does not defend against a PR whose
# content argues with the reviewer (its code and its AGENTS.md are what the
# reviewer reads: a person reads the verdict); a base branch rewritten under
# its name after the label, which fires no event on the PR (main refuses
# force pushes); the laptop's own configuration (which Codex sign-in or home
# is used, git's template directory, a symlinked state directory); a process
# running as the user, which can do whatever this script does; or a comment
# edited on GitHub after it is posted.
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
#             unreadable record, a withheld or conflicting comment, the head,
#             base or merge base moved, the label not confirmed green
#
# Environment: CODEX_REVIEW_MODEL / CODEX_REVIEW_EFFORT override the model and
# effort of a review this call launches, for a deliberate one-off and for the
# unit tests (an attempt keeps the settings it was launched with, so a resumed
# wait reads it against those); CODEX_POLL_INTERVAL (seconds) is for the unit
# tests; XDG_STATE_HOME and CODEX_HOME are read as their owners define them.

set -uo pipefail
# Everything this script creates is the user's alone: the state directory holds
# the review's raw record, withheld text included.
umask 077
# Only absolute PATH entries: an empty or relative entry resolves against the
# working directory, and the review's working directory is the PR's checkout.
IFS=: read -r -a _path_entries <<<"$PATH"
_absolute_path=""
for _entry in "${_path_entries[@]}"; do
  [[ "$_entry" == /* ]] && _absolute_path+="${_absolute_path:+:}$_entry"
done
export PATH="$_absolute_path"
unset _path_entries _entry _absolute_path

REPO="linguistic76/skuel"
# The model and effort a launch asks for. REVIEW_MODEL / REVIEW_EFFORT are the
# settings of the attempt being read: these for a launch, the attempt's own
# (its settings.json) for one already made.
REQUESTED_MODEL="${CODEX_REVIEW_MODEL:-gpt-6.2-astra}"
REQUESTED_EFFORT="${CODEX_REVIEW_EFFORT:-max}"
REVIEW_MODEL=$REQUESTED_MODEL
REVIEW_EFFORT=$REQUESTED_EFFORT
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
# The repository's one secret scan (the pre-commit and pre-push fences): a
# verdict comment it reports is not posted.
SECRET_SCAN="$SCRIPT_DIR/git-hooks/secret-scan.sh"
CREDENTIAL_KEYS="$SCRIPT_DIR/git-hooks/credential-keys.txt"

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
if [[ ! "$REQUESTED_MODEL" =~ ^[A-Za-z0-9._-]+$ || ! "$REQUESTED_EFFORT" =~ ^[a-z]+$ ]]; then
  echo "✗ model or effort is not a plain name (model: $REQUESTED_MODEL, effort: $REQUESTED_EFFORT)" >&2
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

# --- preflight -------------------------------------------------------------

# Sets CODEX_BIN and CODEX_ENV. The CLI and `env` are named by absolute path,
# resolved here, before any call enters the PR's checkout. The CLI runs under a
# clean environment: the caller's shell may hold secrets (a direnv-loaded .env,
# for one), and the reviewer's commands inherit what the CLI inherits. auth
# stays where the CLI keeps it (CODEX_HOME, or ~/.codex).
check_tools() {
  local tool missing=() env_bin
  for tool in codex env gh git jq flock setsid realpath sha256sum; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  if (( ${#missing[@]} )); then
    echo "✗ not on PATH: ${missing[*]}" >&2
    return 1
  fi
  CODEX_BIN=$(command -v codex) env_bin=$(command -v env)
  CODEX_ENV=("$env_bin" -i "HOME=$HOME" "PATH=$PATH" "LANG=${LANG:-C.UTF-8}"
             "USER=${USER:-}" "LOGNAME=${LOGNAME:-${USER:-}}" "SHELL=${SHELL:-/bin/bash}")
  [[ -n "${CODEX_HOME:-}" ]] && CODEX_ENV+=("CODEX_HOME=$CODEX_HOME")
  return 0
}

# The model must be in the catalog the signed-in account is served, at the
# effort a launch asks for. The catalog is the CLI's own answer, not a list kept
# here. Only a launch asks: an attempt already made is read against its own
# settings, whatever the catalog offers now.
check_catalog() {
  local models
  if ! models=$("${CODEX_ENV[@]}" "$CODEX_BIN" debug models 2>/dev/null) || [[ -z "$models" ]]; then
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

# GitHub's merge base of the base branch and the given head: where the diff the
# PR shows starts. A base branch rewritten under the same name moves it.
github_merge_base() {
  local sha
  sha=$(gh_retry api "repos/$REPO/compare/$BASE...$1" --jq .merge_base_commit.sha) || sha=""
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || return 1
  printf '%s\n' "$sha"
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

# The state directory is the user's alone: no other account may read the raw
# record (a withheld comment among it) or alter a verdict a later call trusts.
# Made with the umask above; one made before it is closed here, and one this
# user cannot change (another account's) is refused.
make_state_dir() {
  if ! { mkdir -p "$STATE_ROOT/pr-$PR" && chmod 700 "$STATE_ROOT" "$STATE_ROOT/pr-$PR"; } 2>/dev/null; then
    echo "✗ cannot make the state directory $STATE_ROOT/pr-$PR this user's alone" >&2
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

# Removes a run directory's review copy: its worktree and the private bare
# repository the worktree belongs to. Nothing of it is registered anywhere
# else, so nothing else is touched.
remove_review_copy() {
  rm -rf -- "$1/tree" "$1/git"
}

# Stops one running attempt (its whole session) and stamps it stopped.
stop_run() {
  local dir="$1" pid
  pid=$(<"$dir/run.pid")
  kill -TERM -- "-$pid" 2>/dev/null
  for _ in $(seq 1 20); do run_alive "$pid" "$dir" || break; sleep 0.5; done
  run_alive "$pid" "$dir" && kill -KILL -- "-$pid" 2>/dev/null
  date -u +%Y-%m-%dT%H:%M:%SZ > "$dir/stopped"
  remove_review_copy "$dir"
  echo "$pid"
}

# A run for an older head reviews code that is no longer the PR: stop it.
stop_older_runs() {
  local dir sha pid
  for dir in "$STATE_ROOT/pr-$PR"/*/; do
    dir=${dir%/}
    sha=${dir##*/}
    [[ "$sha" =~ ^[0-9a-f]{40}$ && "$sha" != "$HEAD" ]] || continue
    if [[ "$(run_state "$dir")" != running ]]; then
      remove_review_copy "$dir"
      continue
    fi
    pid=$(stop_run "$dir")
    echo "■ stopped the review of an older head ${sha:0:10} (session $pid): the PR's head is now ${HEAD:0:10}"
  done
}

# Variables that would point git at another repository, index or object store
# than the one named on its command line.
GIT_LOCATION_VARS=(-u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_COMMON_DIR
                   -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES)

# git against the run's private repository, under no configuration but its own:
# none global or system, none named in the environment. The checkout writes the
# PR's files, and a filter, fsmonitor or hooks path a user configured would run
# a program on them as this user. No hook runs either.
rgit_in() {
  local where="$1"
  shift
  env "${GIT_LOCATION_VARS[@]}" -u GIT_CONFIG -u GIT_CONFIG_PARAMETERS -u GIT_CONFIG_COUNT \
      GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
      git -c core.hooksPath=/dev/null -C "$where" "$@"
}
rgit() { rgit_in "$DIR/git" "$@"; }

# The fetch into the private repository is the one git call that reads the
# user's configuration: it is how GitHub is reached (a credential helper, a URL
# rewrite). A fetch writes no file of the PR's, and it runs no hook here.
fetch_into_review_repo() {
  env "${GIT_LOCATION_VARS[@]}" \
      git -c core.hooksPath=/dev/null -C "$DIR/git" fetch --quiet --no-tags --no-write-fetch-head "$@"
}

# Prepares the review copy of the PR head: a private bare repository in the run
# directory holding origin/<base> and the head, and a detached worktree of the
# head. Both refs are fetched into it from the repository's origin, borrowing
# the repository's objects for the transfer; the objects the two refs reach are
# then copied in and the loan ended, so the reviewer reads no other object of
# the repository's (a local commit, a blob staged once and dropped). Nothing is
# fetched into the repository itself. Refuses unless the fetched head is
# GitHub's and the merge base GitHub's. Sets MERGE_BASE.
prepare_tree() {
  local url objects fetched
  remove_review_copy "$DIR"
  url=$(git -C "$REPO_ROOT" remote get-url origin 2>/dev/null) \
    && objects="$(git -C "$REPO_ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)/objects" \
    && [[ -n "$url" && -d "$objects" ]] \
    || { echo "✗ cannot read the repository's origin or its object directory" >&2; return 1; }
  # No template directory (GIT_TEMPLATE_DIR, or one a git config names) is
  # copied into what the reviewer may read.
  if ! { mkdir -p "$DIR/git" && rgit init --quiet --bare --template= . \
         && printf '%s\n' "$objects" > "$DIR/git/objects/info/alternates"; } >/dev/null 2>&1; then
    echo "✗ could not create the review copy's repository in $DIR" >&2
    remove_review_copy "$DIR"
    return 1
  fi
  if ! fetch_into_review_repo "$url" "+refs/heads/$BASE:refs/remotes/origin/$BASE" \
                              "+refs/pull/$PR/head:refs/review/head"; then
    echo "✗ could not fetch $BASE and refs/pull/$PR/head" >&2
    remove_review_copy "$DIR"
    return 1
  fi
  fetched=$(rgit rev-parse --verify --quiet "refs/review/head^{commit}" 2>/dev/null)
  if [[ "$fetched" != "$HEAD" ]]; then
    echo "✗ the fetched head ${fetched:0:10} is not GitHub's head ${HEAD:0:10} — not reviewing" >&2
    remove_review_copy "$DIR"
    return 1
  fi
  if ! { rgit repack -a -d -q && rm -f "$DIR/git/objects/info/alternates" \
         && rgit worktree add --quiet --detach "$TREE" "$HEAD"; } >/dev/null 2>&1; then
    echo "✗ could not prepare the review copy in $DIR" >&2
    remove_review_copy "$DIR"
    return 1
  fi
  MERGE_BASE=$(rgit merge-base "origin/$BASE" "$HEAD" 2>/dev/null)
  if [[ "$(rgit_in "$TREE" rev-parse HEAD 2>/dev/null)" != "$HEAD" || ! "$MERGE_BASE" =~ ^[0-9a-f]{40}$ ]]; then
    echo "✗ the review copy does not hold ${HEAD:0:10} with a merge base on origin/$BASE" >&2
    remove_review_copy "$DIR"
    return 1
  fi
  if [[ "$MERGE_BASE" != "$GITHUB_MERGE_BASE" ]]; then
    echo "✗ the review would diff from ${MERGE_BASE:0:10}, not GitHub's merge base ${GITHUB_MERGE_BASE:0:10} — not reviewing" >&2
    remove_review_copy "$DIR"
    return 1
  fi
}

# --- the review's arguments and sandbox --------------------------------------

# Paths the reviewer's commands must not see; the pre-launch check fails on any.
# The repository's git config can carry a credential (a token in a remote URL,
# an authorization header), and its object store unpublished work, so both are
# among them.
denied_paths() {
  local gitdir
  gitdir=$(git -C "$REPO_ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || gitdir="$REPO_ROOT/.git"
  DENIED_PATHS=("$CODEX_DIR/auth.json" "$HOME/.ssh" "$HOME/.gnupg" "$HOME/.config/gh"
                "$HOME/.local/share/keyrings" "$HOME/.git-credentials" "$HOME/.gitconfig"
                "$gitdir/config" "$gitdir/objects" "$REPO_ROOT/app/.env" "$REPO_ROOT/app")
}

toml_safe() {
  [[ "$1" != *'"'* && "$1" != *\\* && "$1" =~ ^/[[:print:]]+$ ]]
}

# The npm install of the CLI ships the sandbox launcher and its own rg, so the
# reviewer may read that package (the CLI itself adds read on its own helper
# under $CODEX_HOME/tmp).
codex_package_root() {
  local entry
  entry=$(readlink -f "$CODEX_BIN") || return 1
  [[ "${entry##*/}" == "codex.js" ]] || return 1
  dirname "$(dirname "$entry")"
}

# Sets MODEL_ARGS, SANDBOX_ARGS and REVIEW_ONLY_ARGS. The permissions profile
# denies the whole file system, then grants read on: the platform's tool paths
# (:minimal), the session's workspace root (the worktree), the run's private
# repository and the CLI's package. `default_permissions` is how a profile is
# selected; `sandbox_mode` would override it, so it is never passed. The tool
# calls inherit only the core variables. Connected apps (the account's
# integrations, a GitHub connector among them) are turned off, and the review
# loads neither the user's CLI configuration (an MCP server it names would start
# with the session, outside the sandbox) nor the user's or the checkout's
# execution rules: the reviewer reads the worktree and nothing else.
review_args() {
  local pkg fs
  toml_safe "$DIR/git" || { echo "✗ unusable path for the review sandbox: $DIR/git" >&2; return 1; }
  fs="\":root\"=\"deny\", \":minimal\"=\"read\", \":workspace_roots\"={\".\"=\"read\"}, \"$DIR/git\"=\"read\""
  if pkg=$(codex_package_root) && toml_safe "$pkg"; then
    fs+=", \"$pkg\"=\"read\""
  fi
  MODEL_ARGS=(-c "model=\"$REVIEW_MODEL\"" -c "review_model=\"$REVIEW_MODEL\""
              -c "model_reasoning_effort=\"$REVIEW_EFFORT\"")
  SANDBOX_ARGS=(-c "default_permissions=\"$PROFILE\""
                -c "permissions.$PROFILE.filesystem={$fs}"
                -c 'shell_environment_policy.inherit="core"'
                -c 'features.apps=false')
  REVIEW_ONLY_ARGS=(--ignore-user-config --ignore-rules)
}

# Runs the review's sandbox once without a model: it must read the worktree's
# history down to the merge base the review diffs against (a control: an empty
# answer is not a pass) and see none of the denied paths.
check_sandbox() {
  local out rc head_seen seen
  # shellcheck disable=SC2016  # the inner script expands its own arguments
  out=$("${CODEX_ENV[@]}" "$CODEX_BIN" sandbox -P "$PROFILE" -C "$TREE" "${SANDBOX_ARGS[@]}" -- \
        sh -c 'git merge-base "$1" HEAD 2>/dev/null || echo unreadable
               shift; for p in "$@"; do [ -e "$p" ] && printf "SEEN %s\n" "$p"; done; exit 0' \
        check "origin/$BASE" "${DENIED_PATHS[@]}" 2>"$DIR/sandbox-check.err")
  rc=$?
  if (( rc != 0 )); then
    echo "✗ the review sandbox could not be checked (codex sandbox exited $rc):" >&2
    tail -n 5 "$DIR/sandbox-check.err" >&2
    return 1
  fi
  head_seen=$(head -n 1 <<<"$out")
  if [[ "$head_seen" != "$MERGE_BASE" ]]; then
    echo "✗ the review sandbox cannot read the worktree's history down to its merge base (it answered: ${head_seen:-nothing})" >&2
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

# The settings an attempt was launched with, written before it starts: a later
# call (a resumed wait, a plain run that attaches) reads the attempt against
# these, not against its own environment.
write_settings() {
  jq -n --arg model "$REVIEW_MODEL" --arg effort "$REVIEW_EFFORT" --arg base "$BASE" \
        --arg merge_base "$MERGE_BASE" \
        '{model: $model, effort: $effort, base: $base, merge_base: $merge_base}' \
    > "$DIR/settings.json.tmp" && mv "$DIR/settings.json.tmp" "$DIR/settings.json"
}

# One field of what the head's attempt reviewed (base, merge_base): from its
# verdict, else from its settings; empty when it records neither. The base is
# the branch name, without `origin/`.
attempt_field() {
  local file
  for file in "$DIR/verdict.json" "$DIR/settings.json"; do
    [[ -f "$file" ]] || continue
    jq -r --arg f "$1" '.[$f] // empty | sub("^origin/"; "")' "$file" 2>/dev/null
    return 0
  done
}

# The attempt's identity, written at launch: a call that waited unlocked reads
# only the attempt it waited on.
attempt_id() {
  cat "$DIR/attempt" 2>/dev/null
}

# Takes the model and effort the attempt was launched with, when it says, to
# read it against those.
load_settings() {
  local model effort
  [[ -f "$DIR/settings.json" ]] || return 0
  model=$(jq -r '.model // empty' "$DIR/settings.json" 2>/dev/null)
  effort=$(jq -r '.effort // empty' "$DIR/settings.json" 2>/dev/null)
  if [[ ! "$model" =~ ^[A-Za-z0-9._-]+$ || ! "$effort" =~ ^[a-z]+$ ]]; then
    echo "✗ $DIR/settings.json does not name a model and an effort" >&2
    return 1
  fi
  if [[ "$model/$effort" != "$REQUESTED_MODEL/$REQUESTED_EFFORT" ]]; then
    echo "  this attempt was launched on $model at reasoning $effort; it is read against those"
  fi
  REVIEW_MODEL=$model REVIEW_EFFORT=$effort
}

launch() {
  REVIEW_MODEL=$REQUESTED_MODEL REVIEW_EFFORT=$REQUESTED_EFFORT
  check_catalog || return 1
  mkdir -p "$DIR" || return 1
  printf '%s-%s\n' "$(date +%s%N)" "$$" > "$DIR/attempt"
  date -u +%Y-%m-%dT%H:%M:%SZ > "$DIR/started"
  # A refusal before the review starts was printed and nothing ran: the attempt
  # goes, so the next plain run launches.
  prepare_tree || { rm -rf -- "$DIR"; return 1; }
  denied_paths
  review_args || { rm -rf -- "$DIR"; return 1; }
  check_sandbox || { rm -rf -- "$DIR"; return 1; }
  write_settings || { rm -rf -- "$DIR"; return 1; }
  print_last_known_windows
  # The review must not hold this script's lock (fd 9): the lock is for the
  # calls that decide and post, not for the twenty minutes the review runs.
  # shellcheck disable=SC2016  # the wrapper expands its own arguments
  setsid bash -c '
    dir=$1 tree=$2
    shift 2
    echo $$ > "$dir/run.pid.tmp" && mv "$dir/run.pid.tmp" "$dir/run.pid"
    cd "$tree" || { echo 1 > "$dir/exit"; exit 1; }
    "$@" < /dev/null > "$dir/events.jsonl" 2> "$dir/stderr.log"
    echo $? > "$dir/exit.tmp" && mv "$dir/exit.tmp" "$dir/exit"
  ' skuel-codex-review "$DIR" "$TREE" "${CODEX_ENV[@]}" "$CODEX_BIN" exec review \
    "${REVIEW_ONLY_ARGS[@]}" --base "origin/$BASE" "${MODEL_ARGS[@]}" "${SANDBOX_ARGS[@]}" \
    --json -o "$DIR/last-message.md" < /dev/null > /dev/null 2>&1 9>&- &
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
  local rc thread parents children settings reviewer apps target output explanation merge_base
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
  [[ -n "$(first_record "$CHILD_RECORD" 'select(.type == "world_state") | .type')" ]] \
    || { no_verdict "review sub-agent record: no world_state (the tools it was offered)"; return 1; }
  apps=$(jq -r 'select(.type == "world_state") | (.payload.state.tools // {})
                | if type == "object" then keys[] elif type == "array" then .[] | (.name? // .) else "unrecognised" end
                | strings | select(startswith("mcp__") or . == "unrecognised")' "$CHILD_RECORD" 2>/dev/null \
         | sort -u | head -n 3 | paste -sd ' ')
  [[ -z "$apps" ]] \
    || { no_verdict "review sub-agent record: world_state.tools offered the reviewer connected-app or MCP tools ($apps …)"; return 1; }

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

  # Written whole, then renamed: the file's existence is what later calls take
  # as a verdict read.
  merge_base=$(jq -r '.merge_base // empty' "$DIR/settings.json" 2>/dev/null)
  jq --arg head "$HEAD" --arg base "origin/$BASE" --arg merge_base "$merge_base" \
     --arg model "$REVIEW_MODEL" --arg effort "$REVIEW_EFFORT" --arg thread "$thread" --arg tree "$TREE" \
     '{head: $head, base: $base, merge_base: $merge_base, model: $model, effort: $effort,
       thread: $thread, tree: $tree, review_output: .}' \
     <<<"$output" > "$DIR/verdict.json.tmp" && mv "$DIR/verdict.json.tmp" "$DIR/verdict.json"
}

# clean | findings — clean is a correct patch with no findings at all. Fails on
# a verdict.json it cannot read.
verdict_kind() {
  jq -r 'if (.review_output.overall_correctness | type) != "string" or (.review_output.findings | type) != "array"
         then error("no review_output")
         elif .review_output.overall_correctness == "patch is correct" and (.review_output.findings | length) == 0
         then "clean" else "findings" end' "$DIR/verdict.json" 2>/dev/null
}

# Writes comment.md from verdict.json: repository-relative paths, no home
# directory, no email address, no token, and no live @-mention (a zero-width
# space follows each `@`, so the text quotes a handle or a login without
# notifying anyone or summoning an app that answers mentions); trimmed to
# COMMENT_CAP.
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
    | ("<!-- \($marker) head=\(.head) base=\(.base | sub("^origin/"; "")) merge-base=\(.merge_base) model=\(.model) effort=\(.effort) verdict=\($kind) findings=\($n) -->\n"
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
    | .[0:$cap]' "$DIR/verdict.json" > "$DIR/comment.md.tmp" || return 1
  # The marker carries a digest of everything below it: two verdicts on one
  # head, base and merge base that say different things never share a marker.
  local digest
  digest=$(tail -n +2 "$DIR/comment.md.tmp" | sha256sum | cut -c1-16) && [[ "$digest" =~ ^[0-9a-f]{16}$ ]] || return 1
  sed "1s/ -->\$/ digest=$digest -->/" "$DIR/comment.md.tmp" > "$DIR/comment.md" && rm -f "$DIR/comment.md.tmp"
}

# Withholds a comment the repository's secret scan reports: a finding that
# quotes a credential would publish another copy of it, where it outlives its
# removal from the branch. The scan is git-hooks/secret-scan.sh itself, both
# halves (a credential's own format; a credential name assigned a value), fed
# the comment as added lines, broken before credential names so a name quoted
# mid-sentence starts a line the way its assignment half reads one. It reads
# two such views: one broken before every name, which puts a reference's
# fallback (`${NAME:-value}`) at the start of a line, and one broken only
# before a name that is not a reference (`$NAME`, `${NAME`), which keeps a
# value built on one (`NAME=${NAME}value`) whole. The scan prints only
# redacted lines, and refuses on an empty or missing list.
check_secrets() {
  local names ref=$'\x01'
  names=$(grep -v -E '^[[:space:]]*(#|$)' "$CREDENTIAL_KEYS" 2>/dev/null | paste -sd '|')
  if [[ ! "$names" =~ ^[A-Z0-9_|]+$ || ! -r "$SECRET_SCAN" ]]; then
    echo "✗ cannot read the secret scan or its credential names ($SECRET_SCAN) — not posting" >&2
    return 1
  fi
  if { sed -E "s/([\"']?)($names)/\n\1\2/g" "$DIR/comment.md"
       sed -E -e "s/[\$](\{?)($names)/\$\1$ref\2/g" \
              -e "s/(^|[^$ref])([\"']?)($names)/\1\n\2\3/g" -e "s/$ref//g" "$DIR/comment.md"
     } | sed 's/^/+ /' | bash "$SECRET_SCAN" "the verdict comment for ${HEAD:0:10}"; then
    return 0
  fi
  echo "✗ the verdict is not posted: the secret scan (git-hooks/secret-scan.sh) did not pass it, above." >&2
  echo "  Read it in $DIR/comment.md; if the secret is real, rotate it and remove it from the" >&2
  echo "  branch, then post the verdict by hand with the secret left out." >&2
  return 1
}

# Posts comment.md once. A comment by this account already carrying this head's,
# base's and merge base's marker is the same verdict when its marker line is
# this one, digest included (a crash between posting and recording it); one
# that says otherwise (another verdict, another model, other findings) stops
# the run: nothing is posted or labeled until a person reconciles the two.
post_comment() {
  local login existing url posted marker
  marker=$(head -n 1 "$DIR/comment.md")
  login=$(gh_retry api user --jq .login) && [[ -n "$login" ]] \
    || { echo "✗ could not read the authenticated login" >&2; return 1; }
  existing=$(gh_retry api --paginate "repos/$REPO/issues/$PR/comments?per_page=100" \
    --jq ".[] | select(.user.login == \"$login\") | select(.body | startswith(\"<!-- $MARKER head=$HEAD base=$BASE merge-base=$VERDICT_MERGE_BASE \")) | [.html_url, (.body | split(\"\n\")[0])] | @tsv") \
    || { echo "✗ could not read the PR's comments" >&2; return 1; }
  existing=$(sed '/^$/d' <<<"$existing" | head -n 1)
  if [[ -n "$existing" ]]; then
    IFS=$'\t' read -r url posted <<<"$existing"
    if [[ "$posted" != "$marker" ]]; then
      echo "✗ the PR already carries a different verdict for ${HEAD:0:10} against $BASE ($url):" >&2
      echo "    posted: $posted" >&2
      echo "    read:   $marker" >&2
      echo "  Nothing is posted or labeled: reconcile the two by hand." >&2
      return 1
    fi
    echo "✓ verdict already on the PR: $url"
    printf '%s\n' "$url" > "$DIR/comment.url"
    return 0
  fi
  jq -n --rawfile body "$DIR/comment.md" '{body: $body}' > "$DIR/comment.json" || return 1
  url=$(gh_retry api --method POST "repos/$REPO/issues/$PR/comments" --input "$DIR/comment.json" --jq .html_url) \
    || { echo "✗ could not post the verdict comment; re-run to post it" >&2; return 1; }
  printf '%s\n' "$url" > "$DIR/comment.url"
  echo "✓ verdict posted: $url"
}

# The label IS the gate's unblock signal. Delegate to the race-safe applier,
# which drains in-flight gate runs and confirms the gate status goes green; it
# is told the reviewed head and base, and refuses to label any other.
apply_label() {
  if "$SCRIPT_DIR/apply_codex_considered.sh" "$PR" 600 "$HEAD" "$BASE" 9>&-; then
    return 0
  fi
  echo "✗ codex-considered NOT confirmed green — re-run when ready:" >&2
  echo "  $APPLY_CMD $PR 600 $HEAD $BASE" >&2
  return 1
}

# Reads an ended run once (its worktree has done its work either way) and
# prints the windows: from the review's own record, or, when the run left none
# (a refusal ends before it), from the newest record written since it started.
read_ended_run() {
  local rc recent
  classify; rc=$?
  remove_review_copy "$DIR"
  if [[ -n "${CHILD_RECORD:-}" ]]; then
    print_windows "after this review" "$CHILD_RECORD"
  else
    mapfile -t recent < <(find "$CODEX_DIR/sessions" -name 'rollout-*.jsonl' -newer "$DIR/started" \
                            -printf '%T@ %p\n' 2>/dev/null | sort -n | cut -d' ' -f2-)
    if (( ${#recent[@]} )); then
      print_windows "after this attempt" "${recent[@]}"
    else
      echo "  usage (after this attempt): no record written since it started"
    fi
  fi
  return "$rc"
}

# Sets the head's attempt aside under a name that says why, so a plain run can
# launch again; the attempt's files are kept.
set_aside() {
  local why="$1" aside
  aside="$DIR.$why-$(date -u +%Y%m%dT%H%M%SZ)"
  mv "$DIR" "$aside" || return 1
  echo "$aside"
}

# Everything above is definitions. Sourcing the file stops here, so the
# functions can be exercised without running the flow. Executed directly, the
# flow below runs as normal.
[[ "${BASH_SOURCE[0]}" != "$0" ]] && return 0

check_tools || exit 1
acquire_token || { echo "✗ could not read gh auth token" >&2; exit 1; }
REPO_ROOT=$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null) \
  || { echo "✗ $SCRIPT_DIR is not in a git repository" >&2; exit 1; }
check_state_root || exit 1
make_state_dir || exit 1

# The lock serialises every call's decisions on this PR: which head is current,
# which run to stop, whether to launch, and the post. The PR is read under it,
# so a call holding an older answer cannot stop the current head's review.
exec 9>"$STATE_ROOT/pr-$PR/.lock"
flock -w 60 9 || { echo "✗ another run of this script holds $STATE_ROOT/pr-$PR/.lock" >&2; exit 1; }
read_pr || exit 1
GITHUB_MERGE_BASE=$(github_merge_base "$HEAD") \
  || { echo "✗ could not read GitHub's merge base of $BASE and ${HEAD:0:10}" >&2; exit 1; }
DIR="$STATE_ROOT/pr-$PR/$HEAD"
TREE="$DIR/tree"
stop_older_runs
STATE=$(run_state "$DIR")
ATTEMPT_BASE=$(attempt_field base)
ATTEMPT_MERGE_BASE=$(attempt_field merge_base)
# An attempt reviews one diff: the head from the merge base on the base branch.
# One made for another (the PR was retargeted, or its base branch rewritten) is
# not this PR's review.
if [[ "$STATE" != absent ]] \
   && [[ ( -n "$ATTEMPT_BASE" && "$ATTEMPT_BASE" != "$BASE" ) \
         || ( -n "$ATTEMPT_MERGE_BASE" && "$ATTEMPT_MERGE_BASE" != "$GITHUB_MERGE_BASE" ) ]]; then
  if [[ "$STATE" == running ]]; then
    pid=$(stop_run "$DIR")
    echo "■ stopped the review of ${HEAD:0:10} from ${ATTEMPT_MERGE_BASE:0:10} on origin/$ATTEMPT_BASE (session $pid): the PR's diff now starts at ${GITHUB_MERGE_BASE:0:10} on $BASE"
  fi
  remove_review_copy "$DIR"
  aside=$(set_aside "other-base") || exit 1
  echo "▶ the attempt for ${HEAD:0:10} reviewed its diff from ${ATTEMPT_MERGE_BASE:0:10} on origin/$ATTEMPT_BASE, not the PR's from ${GITHUB_MERGE_BASE:0:10} on origin/$BASE; it is kept at $aside"
  STATE=absent
fi
if [[ "$STATE" != absent ]]; then
  load_settings || exit 1
fi
if [[ "$STATE" == ended && ! -f "$DIR/verdict.json" ]] && ! read_ended_run; then
  # The first call to read a failure reports it and launches nothing: it may be
  # a usage limit, which is read before a review is tried again.
  if (( RESUME )) || [[ ! -f "$DIR/reported" ]]; then
    : > "$DIR/reported"
    echo "  Nothing is launched. Run without --resume to review ${HEAD:0:10} again." >&2
    exit 1
  fi
  aside=$(set_aside "failed") || exit 1
  echo "▶ the last attempt for ${HEAD:0:10} left no verdict, as reported before; it is kept at $aside — reviewing again"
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

if [[ ! -f "$DIR/verdict.json" ]]; then
  WAITED_ON=$(attempt_id)
  flock -u 9
  wait_for_end
  if (( $? == 3 )); then
    echo "▶ the review of ${HEAD:0:10} is still running after ${DEADLINE}s; nothing is posted."
    echo "  Keep waiting on the same review: $SELF_CMD $PR $DEADLINE --resume"
    exit 3
  fi
  flock -w 60 9 || { echo "✗ another run of this script holds $STATE_ROOT/pr-$PR/.lock" >&2; exit 1; }
  # While this call waited unlocked, another may have set the attempt aside and
  # put a new one in its place: read only the attempt this call waited on.
  case "$(run_state "$DIR")" in
    running)
      echo "▶ another attempt at ${HEAD:0:10} started while this call waited (session $(<"$DIR/run.pid")); nothing is posted."
      echo "  Wait on it: $SELF_CMD $PR $DEADLINE --resume"
      exit 3 ;;
    absent)
      echo "✗ the attempt at ${HEAD:0:10} was set aside by another call while this one waited" >&2
      exit 1 ;;
  esac
  if [[ "$(attempt_id)" != "$WAITED_ON" ]]; then
    echo "✗ the attempt at ${HEAD:0:10} this call waited on was replaced by another call's while it waited;" >&2
    echo "  nothing is read or posted here. Run again to read the one in its place." >&2
    exit 1
  fi
  if [[ ! -f "$DIR/verdict.json" ]]; then
    load_settings || exit 1
    if ! read_ended_run; then
      : > "$DIR/reported"
      echo "  Run without --resume to review ${HEAD:0:10} again." >&2
      exit 1
    fi
  fi
fi

# The lock is held from here through the post: two calls holding one verdict
# post it once.
KIND=$(verdict_kind) || { echo "✗ $DIR/verdict.json holds no readable verdict" >&2; exit 1; }
VERDICT_MERGE_BASE=$(jq -r '.merge_base // empty' "$DIR/verdict.json" 2>/dev/null)
[[ "$VERDICT_MERGE_BASE" =~ ^[0-9a-f]{40}$ ]] \
  || { echo "✗ $DIR/verdict.json names no merge base" >&2; exit 1; }
render_comment || { echo "✗ could not render the verdict comment" >&2; exit 1; }
check_secrets || exit 1
post_comment || exit 1
flock -u 9
ROW=$(gh_retry api "repos/$REPO/pulls/$PR" --jq '[.head.sha, .base.ref] | @tsv') || ROW=""
IFS=$'\t' read -r CURRENT CURRENT_BASE <<<"$ROW"
if [[ "$CURRENT" != "$HEAD" ]]; then
  echo "✗ the PR's head moved to ${CURRENT:0:10} while ${HEAD:0:10} was reviewed: the verdict is" >&2
  echo "  on the PR for ${HEAD:0:10}; nothing is labeled. Run again for the new head." >&2
  exit 1
fi
if [[ "$CURRENT_BASE" != "$BASE" ]]; then
  echo "✗ the PR's base moved to ${CURRENT_BASE:-?} while ${HEAD:0:10} was reviewed against origin/$BASE:" >&2
  echo "  the verdict is on the PR for that base; nothing is labeled. Run again to review against the new one." >&2
  exit 1
fi
CURRENT_MERGE_BASE=$(github_merge_base "$HEAD") || CURRENT_MERGE_BASE=""
if [[ "$CURRENT_MERGE_BASE" != "$VERDICT_MERGE_BASE" ]]; then
  echo "✗ the PR's diff now starts at ${CURRENT_MERGE_BASE:0:10} on $BASE, not at ${VERDICT_MERGE_BASE:0:10} where" >&2
  echo "  ${HEAD:0:10} was reviewed from (its base branch was rewritten): the verdict is on the PR for that" >&2
  echo "  diff; nothing is labeled. Run again to review the new one." >&2
  exit 1
fi
if [[ "$KIND" == clean ]]; then
  apply_label || exit 1
  exit 0
fi
echo "→ Codex returned findings (posted above). READ them; address each or answer it"
echo "  in a PR-side accept/reject consideration note; then apply the label"
echo "  deliberately (race-safe): $APPLY_CMD $PR 600 $HEAD $BASE"
sed -n '2,$p' "$DIR/comment.md"
exit 2
