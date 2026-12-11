"""Tests for scripts/request_codex_review.sh — one Codex CLI review per PR head.

What these hold
---------------
1. A label needs a verdict the script READ: the verdict is the CLI's session
   record (`ExitedReviewMode.review_output`), checked against the model, effort,
   target and sandbox the attempt was launched with, and for no connected-app
   or MCP tool. A run that exits non-zero, prints nothing, never reaches a
   verdict, records an unrecognised verdict, the wrong target, the wrong effort,
   the wrong sandbox or an app tool is exit 1, nothing posted.
2. One review per diff (head, base, merge base): a running review is waited on,
   never launched twice; a verdict already read is posted once, even by two
   calls at once, and one already posted that says otherwise (findings
   included) stops the run; `--resume` never launches; a failure is reported
   before any review is tried again, and a plain run launches again only after
   that, on the requested settings, or over an attempt that reviewed another
   base or merge base (kept aside). The catalog is a launch's check alone. The
   PR is read under the lock, and an attempt replaced while a call waited is
   neither read nor removed.
3. The review reads only what it must: the CLI runs under a clean environment
   with an absolute-only PATH, without the user's CLI configuration or rules,
   with connected apps off and a permissions profile that denies the file
   system's root and reads the worktree, its private repository and the
   platform's tools, never the repository's git directory; the script refuses
   to launch when its sandbox check can see a denied path or cannot read the
   worktree's history. The state directory is the user's alone.
4. What is reviewed is the PR's fetched head, in a worktree of a private
   repository outside the repository holding only what the head and base reach,
   whatever the repository's own checkout holds; no git hook or user git filter
   runs on its checkout, nothing is fetched into or registered in the
   repository, and the copy is removed once the run is read. A merge base
   GitHub does not name is not reviewed.
5. The posted comment is built from the record, names its head, base, merge
   base, model, effort and a digest of its text in a marker the Codex Review
   Gate reads, carries no absolute path, home directory, email address or
   token, and is withheld when the repository's secret scan reports it (a
   format, or a credential name assigned a value). A clean verdict is labeled
   only while the PR has the head, base and merge base reviewed, and the
   applier is told the head and base.
6. The label needs a review of the head on the PR, whichever reviewer read it:
   the applier refuses (exit 5) unless a Codex verdict comment, CodeRabbit's
   summary covering the head with its check passed, or a summoned Kody's
   verdict is there, and a read of them that failed labels nothing. A label
   the applier wrote on a PR that moved as it was written is removed again.

Approach: each test builds a throwaway "origin" (a bare repository holding
`main` and `refs/pull/7/head`) and a clone of it; the real scripts are copied
into the clone's `app/scripts/`. Stub `codex` and `gh` executables on PATH
answer as the real ones do in the shapes measured on the CLI (0.174.0) and the
GitHub API. The stub `codex` is configured through a file beside it, because
the script runs the CLI under `env -i`. Neither stub reaches a network.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import pytest

from tests.unit.scripts._github_pr_stub import (
    coderabbit_run,
    coderabbit_summary_body,
    codex_verdict_body,
    minutes_ago,
)

APP_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = APP_ROOT / "scripts"
PR = "7"
MODEL = "gpt-6.2-astra"
EFFORT = "high"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}

CODEX_STUB = r'''#!/usr/bin/env -S python3 -S
"""Stub Codex CLI: `debug models`, `sandbox`, `exec review`, as 0.174.0 answers them."""
import json, os, pathlib, subprocess, sys, time, uuid

BIN = pathlib.Path(__file__).resolve().parent
CONF = json.loads((BIN / "codex.json").read_text())
args = sys.argv[1:]


def compact(obj):
    return json.dumps(obj, separators=(",", ":"))


def git_head(cwd):
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True)
    return out.stdout.strip()


call = {"argv": args, "cwd": os.getcwd(), "env": sorted(os.environ)}
if args[:2] == ["exec", "review"]:
    call["head"] = git_head(os.getcwd())
with open(BIN / "codex.calls", "a") as fh:
    fh.write(compact(call) + "\n")

if args[:2] == ["debug", "models"]:
    print(compact(CONF["catalog"]))
    sys.exit(0)

if args[:1] == ["sandbox"]:
    time.sleep(CONF.get("sandbox_delay", 0))
    mode = CONF.get("sandbox", "enforce")
    if mode == "fail":
        print("bwrap: setting up the sandbox failed", file=sys.stderr)
        sys.exit(1)
    if mode == "blind":
        sys.exit(0)
    # "enforce" answers as a working sandbox does: the command runs in the
    # worktree and every denied path is invisible; "leak" shows what exists.
    cwd = args[args.index("-C") + 1]
    out = subprocess.run(args[args.index("--") + 1:], cwd=cwd, capture_output=True, text=True)
    lines = out.stdout.splitlines()
    if mode != "leak":
        lines = [line for line in lines if not line.startswith("SEEN ")]
    print("\n".join(lines))
    sys.exit(out.returncode)

if args[:2] != ["exec", "review"]:
    print(f"stub codex: unexpected invocation {args}", file=sys.stderr)
    sys.exit(64)

cfg, base, last = {}, None, None
i = 2
while i < len(args):
    if args[i] == "-c":
        key, _, raw = args[i + 1].partition("=")
        cfg[key] = raw.strip('"') if raw.startswith('"') else raw
        i += 2
    elif args[i] == "--base":
        base = args[i + 1]
        i += 2
    elif args[i] == "-o":
        last = args[i + 1]
        i += 2
    else:
        i += 1

mode = CONF.get("mode", "clean")
if mode == "usage":
    print("error: unexpected argument '--no-such-flag' found", file=sys.stderr)
    sys.exit(2)
if mode == "silent":
    sys.exit(0)
thread = str(uuid.uuid4())
print(compact({"type": "thread.started", "thread_id": thread}), flush=True)

if mode == "hang":
    while not (BIN / "release").exists():
        time.sleep(0.1)
    mode = CONF.get("after_hang", "clean")
if CONF.get("move_head"):
    (BIN / "head").write_text(CONF["move_head"])
if CONF.get("move_base"):
    (BIN / "base").write_text(CONF["move_base"])
if CONF.get("move_merge_base"):
    (BIN / "merge_base").write_text(CONF["move_merge_base"])

model = cfg.get("model")
effort = cfg.get("model_reasoning_effort")
profile = cfg.get("default_permissions", ":read-only")
fs = next((v for k, v in cfg.items() if k.endswith(".filesystem")), "")
root = "deny" if '":root"="deny"' in fs else "read"
target = {"type": "baseBranch", "branch": base}
if mode == "wrong-target":
    target = {"type": "commit", "sha": "0" * 40}
if mode == "wrong-effort":
    effort = "low"
if mode == "wrong-profile":
    profile, root = ":read-only", "read"

explanation = CONF.get("explanation", "The change renames a constant; behaviour is unchanged.")
findings = [
    {
        "title": f["title"],
        "body": f["body"],
        "confidence_score": 0.9,
        "priority": 2,
        "code_location": {
            "absolute_file_path": os.path.join(os.getcwd(), f["path"]),
            "line_range": {"start": f["start"], "end": f["end"]},
        },
    }
    for f in CONF.get("findings", [])
]
output = {
    "findings": findings,
    "overall_correctness": "patch is incorrect" if findings else "patch is correct",
    "overall_explanation": explanation,
    "overall_confidence_score": 0.9,
}
if mode == "unparsed":
    output = {"findings": [], "overall_correctness": "", "overall_explanation": explanation}
if mode in ("fail", "interrupted"):
    output = None

day = pathlib.Path(os.environ.get("CODEX_HOME") or os.path.join(os.environ["HOME"], ".codex"))
day = day / "sessions" / "2026" / "12" / "06"
day.mkdir(parents=True, exist_ok=True)
child = str(uuid.uuid4())
parent_lines = [
    {"type": "session_meta", "payload": {"id": thread, "parent_thread_id": None, "source": "exec"}},
    {"type": "event_msg", "payload": {"type": "thread_settings_applied", "thread_settings": {
        "model": model, "reasoning_effort": effort, "cwd": os.getcwd(),
        "active_permission_profile": {"id": profile}}}},
    {"type": "event_msg", "payload": {"type": "item_completed",
                                      "item": {"type": "EnteredReviewMode", "target": target}}},
]
if mode != "interrupted":
    parent_lines.append({"type": "event_msg", "payload": {"type": "item_completed", "item": {
        "type": "ExitedReviewMode", "review_output": output}}})
parent_lines.append({"type": "event_msg", "payload": {
    "type": "task_complete", "error": "model refused" if mode == "fail" else None}})
(day / f"rollout-2026-12-06T00-00-00-{thread}.jsonl").write_text(
    "".join(compact(line) + "\n" for line in parent_lines))
limits = {"primary": {"used_percent": 41.0, "window_minutes": 300, "resets_at": 1796560129},
          "secondary": {"used_percent": 22.0, "window_minutes": 10080, "resets_at": 1796891801},
          "plan_type": "team", "rate_limit_reached_type": None}
# The account's connected apps are offered to the reviewer unless turned off.
state = {"agents_md": {"directory": os.getcwd(), "text": "# AGENTS.md"}}
if cfg.get("features.apps") != "false" or mode == "apps":
    state["tools"] = {"mcp__codex_apps__github": {}, "mcp__codex_apps__search_service": {}}
child_lines = [
    {"type": "session_meta", "payload": {"id": child, "parent_thread_id": thread,
                                         "source": {"subagent": "review"}}},
    {"type": "world_state", "payload": {"full": True, "state": state}},
    {"type": "turn_context", "payload": {
        "model": model, "effort": effort, "active_permission_profile": {"id": profile},
        "permission_profile": {"type": "managed", "file_system": {"type": "restricted", "entries": [
            {"path": {"type": "special", "value": {"kind": "root"}}, "access": root}]}}}},
    {"timestamp": "2026-12-06T09:00:00.000Z", "type": "event_msg",
     "payload": {"type": "token_count", "rate_limits": limits}},
]
(day / f"rollout-2026-12-06T00-00-01-{child}.jsonl").write_text(
    "".join(compact(line) + "\n" for line in child_lines))

if mode == "fail":
    print("ERROR: The model is not supported when using Codex with a ChatGPT account.", file=sys.stderr)
    for event in ({"type": "error", "message": "The model is not supported."},
                  {"type": "item.completed", "item": {"type": "agent_message",
                   "text": "Review was interrupted. Please re-run /review and wait for it to complete."}},
                  {"type": "turn.failed", "error": {"message": "The model is not supported."}}):
        print(compact(event))
    if last:
        pathlib.Path(last).write_text("")
    sys.exit(1)

text = explanation
if mode == "interrupted":
    text = "Review was interrupted. Please re-run /review and wait for it to complete."
if findings:
    text += "\n\nFull review comments:\n" + "\n".join(f"- {f['title']}" for f in findings)
print(compact({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
print(compact({"type": "turn.completed", "usage": {"input_tokens": 0, "output_tokens": 0}}))
if last:
    pathlib.Path(last).write_text(text)
sys.exit(0)
'''

GH_STUB = r"""#!/usr/bin/env bash
# Stub gh: the PR read, the merge base, the comments, the reviewers' check runs,
# the label and the gate status, as the API answers them: the PR, the
# comparison, the comment list and the check runs are JSON the caller's --jq
# runs on. A comment whose login ends in "[bot]" is a Bot's.
BIN=$(cd "$(dirname "$0")" && pwd)
printf '%s\n' "$*" >> "$BIN/gh.calls"
if [[ "$1 $2" == "auth token" ]]; then echo stub-token; exit 0; fi
[[ "$1" == api ]] || exit 64
shift
jq_arg="" method="" input="" field="" path=""
while (( $# )); do
  case "$1" in
    --jq) jq_arg=$2; shift 2 ;;
    --method) method=$2; shift 2 ;;
    --input) input=$2; shift 2 ;;
    -f) field=$2; shift 2 ;;
    --paginate) shift ;;
    *) path=$1; shift ;;
  esac
done
# A push or a retarget is simulated on the label applier's Nth read of the PR
# (move_<head|base>_on_applier_read.<N>): before its first, it lands between
# the reviewer's last read and the applier's; later, while the applier waits.
if grep -q -s apply_codex_considered "/proc/$PPID/cmdline" && [[ "$path" =~ /pulls/[0-9]+$ ]]; then
  reads=$(( $(cat "$BIN/applier_reads" 2>/dev/null || echo 0) + 1 ))
  echo "$reads" > "$BIN/applier_reads"
  for what in head base merge_base; do
    [[ -f "$BIN/move_${what}_on_applier_read.$reads" ]] && mv "$BIN/move_${what}_on_applier_read.$reads" "$BIN/$what"
  done
  # fail_applier_read.<N>: that read answers an error, as a flaky API does.
  if [[ -f "$BIN/fail_applier_read.$reads" ]]; then
    echo "HTTP 502: Bad Gateway (https://api.github.com/$path)" >&2
    exit 1
  fi
fi
head=$(<"$BIN/head")
base=main
[[ -f "$BIN/base" ]] && base=$(<"$BIN/base")
if [[ "$path" == user ]]; then
  echo someone
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/pulls/[0-9]+$ ]]; then
  jq -n -r --arg s "${STUB_PR_STATE:-open}" --arg h "$head" --arg b "$base" \
    '{state: $s, created_at: "2026-01-01T00:00:00Z",
      head: {sha: $h, ref: "feature", repo: {full_name: "o/r"}}, base: {ref: $b}}' | jq -r "$jq_arg"
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/activity\? ]]; then
  # The pushes to a branch. The head's: none on record unless a test writes
  # them. The base's: unless a test writes them, one old push ending at its tip.
  branch=${path#*refs%2Fheads%2F}
  branch=${branch%%&*}
  if [[ "$branch" == feature ]]; then
    if [[ -f "$BIN/activity.head.json" ]]; then jq -r "$jq_arg" "$BIN/activity.head.json"; fi
  elif [[ -f "$BIN/activity.base.json" ]]; then
    jq -r "$jq_arg" "$BIN/activity.base.json"
  else
    tip=$(git -C "$(<"$BIN/origin")" rev-parse "refs/heads/$branch") || exit 1
    jq -n --arg t "$tip" '[{timestamp: "2026-01-01T00:00:00Z", before: ("f" * 40), after: $t}]' | jq -r "$jq_arg"
  fi
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/compare/[0-9a-f]{40}\.\.\.[0-9a-f]+$ ]]; then
  # The merge base from the base branch as it stood at one commit.
  jq -n --arg m "$(<"$BIN/merge_base_before")" '{merge_base_commit: {sha: $m}}' | jq -r "$jq_arg"
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/compare/(.+)\.\.\.([0-9a-f]+)$ ]]; then
  if [[ -f "$BIN/merge_base" ]]; then
    merge_base=$(<"$BIN/merge_base")
  else
    merge_base=$(git -C "$(<"$BIN/origin")" merge-base "refs/heads/${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}") \
      || { echo "HTTP 404: No common ancestor" >&2; exit 1; }
  fi
  tip=$(git -C "$(<"$BIN/origin")" rev-parse "refs/heads/${BASH_REMATCH[1]}" 2>/dev/null || echo "")
  jq -n --arg m "$merge_base" --arg t "$tip" '{merge_base_commit: {sha: $m}, base_commit: {sha: $t}}' | jq -r "$jq_arg"
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/issues/[0-9]+/comments ]]; then
  mkdir -p "$BIN/posts"
  if [[ "$method" == POST ]]; then
    if [[ -f "$BIN/fail_post" ]]; then echo "HTTP 502: Bad Gateway" >&2; exit 1; fi
    [[ -f "$BIN/post_delay" ]] && sleep "$(<"$BIN/post_delay")"
    n=$(( $(find "$BIN/posts" -name '*.md' | wc -l) + 1 ))
    jq -j .body "$input" > "$BIN/posts/$n.md"
    echo "https://example.invalid/comment/$n"
  else
    for post in "$BIN"/posts/*.md; do
      [[ -f "$post" ]] || continue
      n=$(basename "$post" .md)
      login=someone
      [[ -f "$BIN/posts/$n.login" ]] && login=$(<"$BIN/posts/$n.login")
      kind=User assoc=OWNER
      [[ "$login" == *"[bot]" ]] && kind=Bot assoc=NONE
      [[ -f "$BIN/posts/$n.assoc" ]] && assoc=$(<"$BIN/posts/$n.assoc")
      jq -n --rawfile body "$post" --arg u "https://example.invalid/comment/$n" --arg l "$login" --arg k "$kind" --arg a "$assoc" \
        --arg t "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        '{body: $body, html_url: $u, user: {login: $l, type: $k}, author_association: $a, created_at: $t, updated_at: $t}'
    done | jq -s . | jq -r "$jq_arg"
  fi
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/commits/[0-9a-f]+/check-runs ]]; then
  # fail_evidence_read: the reviewers' check runs cannot be read.
  if [[ -f "$BIN/fail_evidence_read" ]]; then echo "HTTP 502: Bad Gateway" >&2; exit 1; fi
  if [[ -f "$BIN/check_runs.json" ]]; then jq -r "$jq_arg" "$BIN/check_runs.json"; fi
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/pulls/[0-9]+/reviews ]]; then
  :
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/issues/[0-9]+/events ]]; then
  if [[ -f "$BIN/events.json" ]]; then jq -r "$jq_arg" "$BIN/events.json"; fi
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/issues/[0-9]+/labels/codex-considered$ && "$method" == DELETE ]]; then
  rm -f "$BIN/labels"
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/issues/[0-9]+/labels(\?per_page=100)?$ ]]; then
  if [[ -n "$field" ]]; then echo codex-considered > "$BIN/labels"; echo codex-considered
  else
    # strip_label_on_read.<N>: a gate run removed the label before the Nth read of it.
    reads=$(( $(cat "$BIN/label_reads" 2>/dev/null || echo 0) + 1 ))
    echo "$reads" > "$BIN/label_reads"
    [[ -f "$BIN/strip_label_on_read.$reads" ]] && rm -f "$BIN/labels"
    cat "$BIN/labels" 2>/dev/null
  fi
elif [[ "$path" == *actions/runs* ]]; then
  echo 0
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/commits/[0-9a-f]+/status$ ]]; then
  # gate_states: the gate's answers in order, one per line, before it settles
  # on green with the label and red without (a PR with no Python file is
  # green with no label at all).
  if [[ -s "$BIN/gate_states" ]]; then
    head -n 1 "$BIN/gate_states"
    sed -i 1d "$BIN/gate_states"
  elif [[ -f "$BIN/labels" ]]; then echo success; else echo failure; fi
else
  echo "gh stub: unexpected: $path" >&2
  exit 64
fi
exit 0
"""

CATALOG = {
    "models": [
        {
            "slug": MODEL,
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": EFFORT}],
        }
    ]
}


def git(*args: str, cwd: Path) -> str:
    out = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **GIT_ENV},
    )
    return out.stdout.strip()


class StubCall(TypedDict, total=False):
    """One invocation the stub CLI logged; ``head`` only on ``exec review``."""

    argv: list[str]
    cwd: str
    env: list[str]
    head: str


@dataclass
class Rig:
    """One throwaway origin, a clone holding the scripts, and the two stubs."""

    tmp: Path
    origin: Path
    repo: Path
    bin: Path
    home: Path
    state: Path
    codex_home: Path
    pr_head: str
    base_sha: str

    def configure(self, **conf: object) -> None:
        current = json.loads((self.bin / "codex.json").read_text())
        current.update(conf)
        (self.bin / "codex.json").write_text(json.dumps(current))

    def set_github_head(self, sha: str) -> None:
        (self.bin / "head").write_text(sha)

    def set_github_base(self, branch: str) -> None:
        (self.bin / "base").write_text(branch)

    def env(self, **extra: str) -> dict[str, str]:
        return {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "CODEX_HOME": str(self.codex_home),
            "CODEX_POLL_INTERVAL": "1",
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "SKUEL_TEST_SECRET": "must-not-reach-the-cli",
            **extra,
        }

    def run(
        self, *args: str, timeout: float = 60, **extra: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.repo / "app" / "scripts" / "request_codex_review.sh"), PR, *args],
            cwd=self.repo,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=self.env(**extra),
        )

    def popen(self, *args: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            ["bash", str(self.repo / "app" / "scripts" / "request_codex_review.sh"), PR, *args],
            cwd=self.repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env(),
        )

    def calls(self) -> list[StubCall]:
        path = self.bin / "codex.calls"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def reviews(self) -> list[StubCall]:
        return [c for c in self.calls() if c["argv"][:2] == ["exec", "review"]]

    def posts(self) -> list[str]:
        posts = sorted((self.bin / "posts").glob("*.md"), key=lambda p: int(p.stem))
        return [p.read_text() for p in posts]

    def labeled(self) -> bool:
        return (self.bin / "labels").exists()

    def run_dir(self, sha: str | None = None) -> Path:
        return self.state / "skuel" / "codex-review" / f"pr-{PR}" / (sha or self.pr_head)

    def worktrees(self) -> list[str]:
        out = git("worktree", "list", "--porcelain", cwd=self.repo)
        return [line.split(" ", 1)[1] for line in out.splitlines() if line.startswith("worktree ")]

    def release(self) -> None:
        (self.bin / "release").write_text("")

    def lock(self) -> Path:
        path = self.state / "skuel" / "codex-review" / f"pr-{PR}" / ".lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def script(self) -> Path:
        return self.repo / "app" / "scripts" / "request_codex_review.sh"

    def applier(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.repo / "app" / "scripts" / "apply_codex_considered.sh"), PR, *args],
            capture_output=True,
            text=True,
            timeout=60,
            env=self.env(REVIEW_EVIDENCE_RETRY_PAUSE="0"),
        )

    def comment(self, body: str, login: str = "someone", association: str | None = None) -> None:
        """Put a comment on the PR as GitHub holds one: by a User, or a "[bot]" account.

        A User is the repository's owner unless ``association`` says otherwise.
        """
        posts = self.bin / "posts"
        posts.mkdir(exist_ok=True)
        n = len(list(posts.glob("*.md"))) + 1
        (posts / f"{n}.md").write_text(body)
        (posts / f"{n}.login").write_text(login)
        if association:
            (posts / f"{n}.assoc").write_text(association)

    def codex_verdict(self, head: str | None = None) -> str:
        """A Codex verdict comment's body for the PR's diff, or for another head."""
        return codex_verdict_body(head or self.pr_head, merge_base=self.base_sha)

    def coderabbit_reviewed(self, covered: str, conclusion: str | None = "success") -> None:
        """CodeRabbit's summary comment covering ``covered`` and its check run on the head."""
        self.comment(coderabbit_summary_body(covered), "coderabbitai[bot]")
        run = coderabbit_run(
            conclusion, status="completed" if conclusion else "in_progress", pr=int(PR)
        )
        (self.bin / "check_runs.json").write_text(json.dumps({"check_runs": [run]}))

    def push_pr_head(self, message: str, extra: dict[str, str] | None = None) -> str:
        src = self.tmp / "src"
        (src / "app" / "x.py").write_text(f"VALUE = {message!r}\n")
        for name, text in (extra or {}).items():
            (src / name).parent.mkdir(parents=True, exist_ok=True)
            (src / name).write_text(text)
            (src / name).chmod(0o755)
        git("add", "-A", cwd=src)
        git("commit", "-q", "-m", message, cwd=src)
        git("push", "-q", "-f", "origin", f"HEAD:refs/pull/{PR}/head", cwd=self.tmp / "src")
        return git("rev-parse", "HEAD", cwd=self.tmp / "src")


@pytest.fixture
def rig(tmp_path: Path):
    origin = tmp_path / "origin.git"
    src = tmp_path / "src"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    git("init", "-q", "-b", "main", str(src), cwd=tmp_path)
    (src / "app").mkdir()
    (src / "AGENTS.md").write_text("# AGENTS.md\n")
    (src / "app" / "x.py").write_text("VALUE = 1\n")
    git("add", "-A", cwd=src)
    git("commit", "-q", "-m", "base", cwd=src)
    git("remote", "add", "origin", str(origin), cwd=src)
    git("push", "-q", "origin", "main", cwd=src)
    base_sha = git("rev-parse", "HEAD", cwd=src)
    repo = tmp_path / "repo"
    git("clone", "-q", str(origin), str(repo), cwd=tmp_path)
    (repo / "app" / "scripts").mkdir(parents=True)
    for name in ("request_codex_review.sh", "apply_codex_considered.sh", "review_evidence.sh"):
        shutil.copy(SCRIPTS / name, repo / "app" / "scripts" / name)
    (repo / "app" / "scripts" / "git-hooks").mkdir()
    for name in ("secret-scan.sh", "secret-patterns.txt", "credential-keys.txt"):
        shutil.copy(SCRIPTS / "git-hooks" / name, repo / "app" / "scripts" / "git-hooks" / name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("codex", CODEX_STUB), ("gh", GH_STUB)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (bin_dir / "codex.json").write_text(json.dumps({"catalog": CATALOG, "mode": "clean"}))
    (bin_dir / "origin").write_text(str(origin))
    home = tmp_path / "home"
    home.mkdir()
    r = Rig(
        tmp=tmp_path,
        origin=origin,
        repo=repo,
        bin=bin_dir,
        home=home,
        state=tmp_path / "state",
        codex_home=tmp_path / "codex-home",
        pr_head="",
        base_sha=base_sha,
    )
    r.pr_head = r.push_pr_head("rename")
    r.set_github_head(r.pr_head)
    yield r
    # A run a test left going (a hanging stub) is stopped with its session.
    r.release()
    for pid_file in r.state.glob("skuel/codex-review/pr-*/*/run.pid"):
        with contextlib.suppress(ProcessLookupError, ValueError):
            os.killpg(int(pid_file.read_text()), signal.SIGTERM)


FINDING = {
    "title": "[P2] Keep the value an integer",
    "body": "The new value is a string; callers add to it.",
    "path": "app/x.py",
    "start": 1,
    "end": 1,
}


def wait_for(predicate: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


def _stat(pid: int) -> tuple[str, str, int] | None:
    """(comm, state, ppid) of a process, or None when it has no /proc entry."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    comm = text[text.index("(") + 1 : text.rindex(")")]
    state, ppid = text[text.rindex(")") + 2 :].split()[:2]
    return comm, state, int(ppid)


def gone(pid: int) -> bool:
    """The process is not running: no /proc entry, or a zombie nobody reaped
    (a container whose PID 1 does not reap orphans keeps one)."""
    stat = _stat(pid)
    return stat is None or stat[1] in ("Z", "X")


def blocked_on_lock(proc: subprocess.Popen[str]) -> bool:
    """The script has a `flock` child: it is waiting for the PR's lock."""
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            stat = _stat(int(entry.name))
            if stat is not None and stat[0] == "flock" and stat[2] == proc.pid:
                return True
    return False


@contextlib.contextmanager
def holding(lock: Path) -> Iterator[None]:
    """Holds the PR's lock as another call of the script would."""
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def fake_running_attempt(run_dir: Path) -> subprocess.Popen[str]:
    """A live attempt in run_dir as run_state sees one: a session whose command
    line names the wrapper and the directory, with a review copy beside it."""
    run_dir.mkdir(parents=True)
    (run_dir / "started").write_text("2026-12-06T00:00:00Z\n")
    (run_dir / "tree").mkdir()
    (run_dir / "tree" / "sentinel").write_text("the replacement's worktree\n")
    proc = subprocess.Popen(
        # Two commands, so bash stays the process (one would be exec'd in its place).
        ["bash", "-c", "sleep 60; :", "skuel-codex-review", str(run_dir)],
        start_new_session=True,
        text=True,
    )
    (run_dir / "run.pid").write_text(f"{proc.pid}\n")
    return proc


# --- verdicts ---------------------------------------------------------------


class TestVerdicts:
    def test_clean_verdict_is_posted_once_and_labeled(self, rig: Rig) -> None:
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        posts = rig.posts()
        assert len(posts) == 1
        body = posts[0]
        assert body.startswith(
            f"<!-- codex-cli-review head={rig.pr_head} base=main merge-base={rig.base_sha}"
            f" model={MODEL} effort={EFFORT} verdict=clean findings=0 digest="
        )
        assert "The change renames a constant" in body
        assert "**Codex consideration:** clean verdict — no findings to accept or reject." in body
        assert "@codex review" not in body
        assert rig.labeled()

    def test_findings_are_posted_with_repository_paths_and_not_labeled(self, rig: Rig) -> None:
        rig.configure(findings=[FINDING])
        result = rig.run("60")
        assert result.returncode == 2, result.stdout + result.stderr
        (body,) = rig.posts()
        assert "verdict=findings findings=1 digest=" in body
        assert "**[P2] Keep the value an integer** — `app/x.py:1`" in body
        assert str(rig.tmp) not in body
        assert "Codex consideration" not in body
        assert not rig.labeled()
        assert "Keep the value an integer" in result.stdout

    @pytest.mark.parametrize(
        ("mode", "named"),
        [
            ("fail", "codex exited 1"),
            ("silent", "events.jsonl"),
            ("interrupted", "ExitedReviewMode"),
            ("unparsed", "overall_correctness"),
            ("wrong-target", "EnteredReviewMode.target"),
            ("wrong-effort", "reasoning_effort"),
            ("wrong-profile", "active_permission_profile"),
            ("usage", "codex exited 2"),
        ],
    )
    def test_anything_but_a_recognised_verdict_is_exit_1_and_names_what_is_missing(
        self, rig: Rig, mode: str, named: str
    ) -> None:
        rig.configure(mode=mode)
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert named in result.stderr
        assert rig.posts() == []
        assert not rig.labeled()

    def test_a_refusal_by_the_cli_prints_its_own_lines(self, rig: Rig) -> None:
        rig.configure(mode="fail")
        result = rig.run("60")
        assert "not supported when using Codex with a ChatGPT account" in result.stderr

    def test_a_posted_verdict_that_differs_stops_for_reconciliation(self, rig: Rig) -> None:
        # The PR already holds this head's verdict with findings (state lost, or
        # another machine): a clean record now does not label over it.
        posts = rig.bin / "posts"
        posts.mkdir()
        (posts / "1.md").write_text(
            f"<!-- codex-cli-review head={rig.pr_head} base=main merge-base={rig.base_sha}"
            f" model={MODEL} effort={EFFORT} verdict=findings findings=1 digest=0123456789abcdef"
            " -->\n**Codex review:** 1 finding\n"
        )
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "already carries a different verdict" in result.stderr
        assert len(rig.posts()) == 1
        assert not rig.labeled()

    @pytest.mark.parametrize(
        ("quoted", "label"),
        [
            ("sk_" + "live_" + "a1" * 12, "Stripe live key"),
            ("hf_" + "b2" * 17, "HuggingFace token"),
        ],
        ids=["stripe-live-key", "huggingface-token"],
    )
    def test_a_verdict_quoting_a_secret_format_is_withheld(
        self, rig: Rig, quoted: str, label: str
    ) -> None:
        rig.configure(
            findings=[{**FINDING, "body": f"The fixture commits {quoted} in plain text."}]
        )
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert label in result.stderr
        assert "not posted" in result.stderr
        assert rig.posts() == []

    @pytest.mark.parametrize(
        "quoted",
        [
            "The fixture sets NEO4J_PASSWORD=" + "q7" * 12 + " in plain text.",
            "It reads `SESSION_SECRET_KEY=" + "Zx9" * 8 + "` from the committed file.",
            'The JSON holds {"OPENAI_API_KEY": "' + "k4" * 12 + '"} verbatim.',
            "Compose sets NEO4J_PASSWORD=${NEO4J_PASSWORD}" + "q7" * 12 + " by concatenation.",
            "The env has export SESSION_SECRET_KEY=$SESSION_SECRET_KEY-" + "Zx9" * 8 + " today.",
            "It falls back to ${NEO4J_PASSWORD:-" + "q7" * 12 + "} when unset.",
        ],
        ids=[
            "mid-sentence",
            "inline-code",
            "data-literal",
            "brace-reference",
            "bare-reference",
            "reference-fallback",
        ],
    )
    def test_a_verdict_quoting_a_credential_assignment_is_withheld(
        self, rig: Rig, quoted: str
    ) -> None:
        # Prefix-free credentials (a password, a session key) have no format of
        # their own: the scan's assignment half reads the name.
        rig.configure(findings=[{**FINDING, "body": quoted}])
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "assignment in the verdict comment" in result.stderr
        assert "not posted" in result.stderr
        assert rig.posts() == []

    @pytest.mark.parametrize(
        "quoted",
        [
            "It reads NEO4J_PASSWORD from the environment and never prints it.",
            "Compose sets NEO4J_PASSWORD=${NEO4J_PASSWORD} with no default.",
        ],
        ids=["name", "reference-only"],
    )
    def test_a_credential_name_with_no_value_is_posted(self, rig: Rig, quoted: str) -> None:
        rig.configure(findings=[{**FINDING, "body": quoted}])
        result = rig.run("60")
        assert result.returncode == 2, result.stdout + result.stderr
        assert len(rig.posts()) == 1

    def test_a_posted_verdict_with_other_findings_of_the_same_count_stops(self, rig: Rig) -> None:
        rig.configure(findings=[FINDING])
        assert rig.run("60").returncode == 2
        shutil.rmtree(rig.run_dir())  # the state is lost; the PR keeps its comment
        rig.configure(findings=[{**FINDING, "title": "[P1] Another finding entirely"}])
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "already carries a different verdict" in result.stderr
        assert len(rig.posts()) == 1
        assert not rig.labeled()

    def test_a_verdict_already_read_needs_no_catalog(self, rig: Rig) -> None:
        # The catalog is a launch's check: a verdict read before the model left
        # it is still posted and read.
        rig.configure(findings=[FINDING])
        assert rig.run("60").returncode == 2
        rig.configure(catalog={"models": []})
        again = rig.run("60", "--resume")
        assert again.returncode == 2, again.stdout + again.stderr
        assert len(rig.reviews()) == 1

    def test_no_secret_patterns_is_a_refusal_to_post(self, rig: Rig) -> None:
        (rig.repo / "app" / "scripts" / "git-hooks" / "secret-patterns.txt").write_text("# none\n")
        result = rig.run("60")
        assert result.returncode == 1
        assert "no patterns loaded" in result.stderr
        assert rig.posts() == []

    @pytest.mark.parametrize(
        ("catalog", "named"),
        [
            (
                {
                    "models": [
                        {"slug": "gpt-other", "supported_reasoning_levels": [{"effort": EFFORT}]}
                    ]
                },
                MODEL,
            ),
            (
                {"models": [{"slug": MODEL, "supported_reasoning_levels": [{"effort": "low"}]}]},
                EFFORT,
            ),
        ],
    )
    def test_a_model_or_effort_the_catalog_lacks_stops_before_any_review(
        self, rig: Rig, catalog: dict[str, object], named: str
    ) -> None:
        rig.configure(catalog=catalog)
        result = rig.run("60")
        assert result.returncode == 1
        assert named in result.stderr
        assert "codex debug models" in result.stderr
        assert rig.reviews() == []


# --- one review per head ------------------------------------------------------


class TestOneReviewPerHead:
    def test_a_review_still_running_is_exit_3_then_resumed_without_a_second_review(
        self, rig: Rig
    ) -> None:
        rig.configure(mode="hang")
        first = rig.run("1")
        assert first.returncode == 3, first.stdout + first.stderr
        assert "--resume" in first.stdout
        assert rig.posts() == []
        pid = int((rig.run_dir() / "run.pid").read_text())
        os.kill(pid, 0)  # still running after this call returned
        # The review copy lives in the run directory and is registered nowhere else.
        assert (rig.run_dir() / "tree" / "app" / "x.py").exists()
        assert rig.worktrees() == [str(rig.repo)]
        rig.release()
        resumed = rig.run("30", "--resume")
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        assert len(rig.reviews()) == 1
        assert len(rig.posts()) == 1

    def test_resume_with_no_run_launches_nothing(self, rig: Rig) -> None:
        result = rig.run("60", "--resume")
        assert result.returncode == 1
        assert "no review of" in result.stderr
        assert rig.reviews() == []

    def test_a_failed_attempt_is_not_resumed_and_a_plain_run_sets_it_aside(self, rig: Rig) -> None:
        rig.configure(mode="fail")
        assert rig.run("60").returncode == 1
        rig.configure(mode="clean")
        resumed = rig.run("60", "--resume")
        assert resumed.returncode == 1
        assert len(rig.reviews()) == 1
        again = rig.run("60")
        assert again.returncode == 0, again.stdout + again.stderr
        assert len(rig.reviews()) == 2
        assert list(rig.run_dir().parent.glob(f"{rig.pr_head}.failed-*"))

    def test_a_failure_first_read_by_a_plain_run_is_reported_before_any_relaunch(
        self, rig: Rig
    ) -> None:
        # The waiting call ran out of time before the CLI refused (a usage limit,
        # say): the next plain run is the first to read the refusal, and reports
        # it rather than trying again.
        rig.configure(mode="hang", after_hang="fail")
        assert rig.run("1").returncode == 3
        rig.release()
        assert wait_for(lambda: (rig.run_dir() / "exit").exists())
        first = rig.run("60")
        assert first.returncode == 1, first.stdout + first.stderr
        assert "codex exited 1" in first.stderr and "Nothing is launched" in first.stderr
        assert len(rig.reviews()) == 1
        rig.configure(mode="clean")
        again = rig.run("60")
        assert again.returncode == 0, again.stdout + again.stderr
        assert len(rig.reviews()) == 2

    def test_a_retry_after_a_failed_attempt_uses_the_requested_settings(self, rig: Rig) -> None:
        rig.configure(mode="fail")
        assert rig.run("60", CODEX_REVIEW_EFFORT="low").returncode == 1
        rig.configure(mode="clean")
        again = rig.run("60")
        assert again.returncode == 0, again.stdout + again.stderr
        _, retry = rig.reviews()
        assert f'model_reasoning_effort="{EFFORT}"' in retry["argv"]

    def test_a_run_that_died_without_an_exit_status_is_no_verdict(self, rig: Rig) -> None:
        rig.configure(mode="hang")
        assert rig.run("1").returncode == 3
        pid = int((rig.run_dir() / "run.pid").read_text())
        os.killpg(pid, signal.SIGKILL)
        assert wait_for(lambda: gone(pid))
        result = rig.run("60", "--resume")
        assert result.returncode == 1
        assert "without an exit status" in result.stderr

    def test_a_plain_run_while_one_is_running_attaches(self, rig: Rig) -> None:
        rig.configure(mode="hang")
        assert rig.run("1").returncode == 3
        attached = rig.popen("30")
        time.sleep(1)
        rig.release()
        out, err = attached.communicate(timeout=60)
        assert attached.returncode == 0, out + err
        assert "no second review" in out
        assert len(rig.reviews()) == 1

    def test_two_plain_runs_at_once_launch_one_review(self, rig: Rig) -> None:
        # The sandbox check is slow, so the second run arrives while the first
        # is still launching: the run directory exists and holds no pid yet.
        rig.configure(mode="hang", sandbox_delay=1.5)
        first = rig.popen("1")
        assert wait_for(lambda: (rig.run_dir() / "started").exists())
        second = rig.popen("1")
        results = [p.communicate(timeout=60) for p in (first, second)]
        assert (first.returncode, second.returncode) == (3, 3), results
        assert len(rig.reviews()) == 1

    def test_a_verdict_already_posted_is_not_posted_again(self, rig: Rig) -> None:
        assert rig.run("60").returncode == 0
        again = rig.run("60")
        assert again.returncode == 0, again.stdout + again.stderr
        assert len(rig.reviews()) == 1
        assert len(rig.posts()) == 1

    def test_a_posted_findings_verdict_is_read_again_as_findings(self, rig: Rig) -> None:
        rig.configure(findings=[FINDING])
        assert rig.run("60").returncode == 2
        again = rig.run("60", "--resume")
        assert again.returncode == 2
        assert len(rig.reviews()) == 1
        assert len(rig.posts()) == 1

    def test_two_calls_holding_one_verdict_post_it_once(self, rig: Rig) -> None:
        rig.configure(findings=[FINDING])
        (rig.bin / "fail_post").write_text("")
        assert rig.run("60").returncode == 1  # verdict read, post refused
        assert (rig.run_dir() / "verdict.json").exists()
        (rig.bin / "fail_post").unlink()
        (rig.bin / "post_delay").write_text("1.5")
        (rig.bin / "gh.calls").write_text("")
        first = rig.popen("60")
        assert wait_for(lambda: "--method POST" in (rig.bin / "gh.calls").read_text())
        second = rig.popen("60")
        results = [p.communicate(timeout=60) for p in (first, second)]
        assert (first.returncode, second.returncode) == (2, 2), results
        assert len(rig.posts()) == 1
        assert len(rig.reviews()) == 1

    def test_an_attempt_replaced_while_a_call_waited_is_not_read_or_removed(self, rig: Rig) -> None:
        # A call waits on an attempt; it ends without a verdict, and before the
        # waiter takes the lock another call sets it aside and launches anew.
        rig.configure(mode="hang", after_hang="fail")
        waiter = rig.popen("60")
        assert wait_for(lambda: (rig.run_dir() / "run.pid").exists())
        with holding(rig.lock()):
            rig.release()
            assert wait_for(lambda: (rig.run_dir() / "exit").exists())
            assert wait_for(lambda: blocked_on_lock(waiter))
            (rig.run_dir()).rename(rig.run_dir().parent / f"{rig.pr_head}.failed-x")
            replacement = fake_running_attempt(rig.run_dir())
        try:
            out, err = waiter.communicate(timeout=60)
            assert waiter.returncode == 3, out + err
            assert "another attempt" in out
            assert (rig.run_dir() / "tree" / "sentinel").exists()
            assert replacement.poll() is None
        finally:
            os.killpg(replacement.pid, signal.SIGTERM)

    def test_a_replacement_that_ended_is_not_read_by_a_call_that_waited_on_another(
        self, rig: Rig
    ) -> None:
        # As above, but the replacement has already ended with a verdict when the
        # waiter takes the lock: it is not the attempt the waiter waited on.
        rig.configure(mode="hang", after_hang="fail")
        waiter = rig.popen("60")
        assert wait_for(lambda: (rig.run_dir() / "run.pid").exists())
        with holding(rig.lock()):
            rig.release()
            assert wait_for(lambda: (rig.run_dir() / "exit").exists())
            assert wait_for(lambda: blocked_on_lock(waiter))
            rig.run_dir().rename(rig.run_dir().parent / f"{rig.pr_head}.failed-x")
            replacement = rig.run_dir()
            replacement.mkdir()
            (replacement / "attempt").write_text("another-attempt\n")
            (replacement / "exit").write_text("0\n")
            verdict = {
                "head": rig.pr_head,
                "base": "origin/main",
                "merge_base": rig.base_sha,
                "model": MODEL,
                "effort": EFFORT,
                "thread": "t",
                "tree": str(replacement / "tree"),
                "review_output": {
                    "findings": [],
                    "overall_correctness": "patch is correct",
                    "overall_explanation": "The replacement's verdict.",
                },
            }
            (replacement / "verdict.json").write_text(json.dumps(verdict))
        out, err = waiter.communicate(timeout=60)
        assert waiter.returncode == 1, out + err
        assert "replaced by another call's" in err
        assert rig.posts() == []
        assert not rig.labeled()

    def test_the_head_is_read_under_the_lock(self, rig: Rig) -> None:
        # A call that read the PR before a push must not take the new head's
        # running review for an older head's.
        caller_waits = None
        with holding(rig.lock()):
            caller_waits = rig.popen("1")
            assert wait_for(lambda: blocked_on_lock(caller_waits))
            rig.pr_head = rig.push_pr_head("second push")
            rig.set_github_head(rig.pr_head)
            current = fake_running_attempt(rig.run_dir())
        try:
            out, err = caller_waits.communicate(timeout=60)
            assert caller_waits.returncode == 3, out + err
            assert "stopped" not in out
            assert current.poll() is None
        finally:
            os.killpg(current.pid, signal.SIGTERM)

    def test_a_resumed_wait_reads_the_attempt_against_its_launch_settings(self, rig: Rig) -> None:
        rig.configure(mode="hang")
        assert rig.run("1", CODEX_REVIEW_EFFORT="low").returncode == 3
        rig.release()
        resumed = rig.run("30", "--resume")
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        assert "launched on" in resumed.stdout
        (body,) = rig.posts()
        assert f"model={MODEL} effort=low verdict=clean" in body

    def test_a_run_for_an_older_head_is_stopped(self, rig: Rig) -> None:
        rig.configure(mode="hang")
        assert rig.run("1").returncode == 3
        old_head, old_pid = rig.pr_head, int((rig.run_dir() / "run.pid").read_text())
        rig.pr_head = rig.push_pr_head("second push")
        rig.set_github_head(rig.pr_head)
        rig.configure(mode="clean")
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"stopped the review of an older head {old_head[:10]}" in result.stdout
        assert wait_for(lambda: gone(old_pid))
        assert (rig.run_dir(old_head) / "stopped").exists()
        assert not (rig.run_dir(old_head) / "tree").exists()


# --- what is reviewed -----------------------------------------------------------


class TestWhatIsReviewed:
    def test_the_pr_head_is_reviewed_whatever_the_checkout_holds(self, rig: Rig) -> None:
        git("checkout", "-q", "-b", "other", cwd=rig.repo)
        (rig.repo / "app" / "x.py").write_text("VALUE = 'uncommitted'\n")
        (rig.repo / "app" / "untracked.py").write_text("NEW = 1\n")
        before = (
            git("status", "--porcelain", cwd=rig.repo),
            git("rev-parse", "HEAD", cwd=rig.repo),
        )
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        (review,) = rig.reviews()
        assert review["head"] == rig.pr_head
        assert str(review["cwd"]).startswith(str(rig.state))
        assert (
            git("status", "--porcelain", cwd=rig.repo),
            git("rev-parse", "HEAD", cwd=rig.repo),
        ) == before
        assert git("branch", "--show-current", cwd=rig.repo) == "other"
        assert (rig.repo / "app" / "x.py").read_text() == "VALUE = 'uncommitted'\n"

    def test_a_head_github_does_not_name_is_not_reviewed(self, rig: Rig) -> None:
        rig.set_github_head("f" * 40)
        (rig.bin / "merge_base").write_text(rig.base_sha)
        result = rig.run("60")
        assert result.returncode == 1
        assert "is not GitHub's head" in result.stderr
        assert rig.reviews() == []

    def test_a_head_that_moves_during_the_review_is_posted_for_its_head_and_not_labeled(
        self, rig: Rig
    ) -> None:
        rig.configure(move_head="e" * 40)
        result = rig.run("60")
        assert result.returncode == 1
        (body,) = rig.posts()
        assert f"head={rig.pr_head}" in body
        assert not rig.labeled()
        assert "head moved" in result.stderr

    @pytest.mark.parametrize("mode", ["clean", "fail"])
    def test_no_worktree_is_left_registered(self, rig: Rig, mode: str) -> None:
        rig.configure(mode=mode)
        rig.run("60")
        assert rig.worktrees() == [str(rig.repo)]
        assert not (rig.run_dir() / "tree").exists()
        assert not (rig.run_dir() / "git").exists()

    def test_a_review_copy_left_by_a_crashed_attempt_is_replaced(self, rig: Rig) -> None:
        for leftover in ("tree", "git"):
            (rig.run_dir() / leftover).mkdir(parents=True)
            (rig.run_dir() / leftover / "leftover").write_text("from a crash\n")
        reported = rig.run("60")
        assert reported.returncode == 1  # the crash is reported first
        assert "without an exit status" in reported.stderr
        assert rig.reviews() == []
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert rig.reviews()[0]["head"] == rig.pr_head
        assert not (rig.run_dir() / "tree").exists()
        assert not (rig.run_dir() / "git").exists()

    def test_another_worktree_of_the_repository_is_left_alone(self, rig: Rig) -> None:
        # A worktree whose directory is gone (an unmounted drive) keeps its
        # registration: the review touches no registration of the repository.
        elsewhere = rig.tmp / "elsewhere"
        git("worktree", "add", "-q", "--detach", str(elsewhere), "HEAD", cwd=rig.repo)
        shutil.rmtree(elsewhere)
        assert rig.run("60").returncode == 0
        assert str(elsewhere) in rig.worktrees()

    def test_no_git_hook_runs_on_the_checkout_of_the_pr_head(self, rig: Rig) -> None:
        # The repository and the user's global config both name a hooks path
        # relative to the worktree, and the PR head carries a hook there.
        marker = rig.tmp / "the-pr-hook-ran"
        hook = f"#!/bin/sh\ntouch {marker}\n"
        git("config", "core.hooksPath", "app/scripts/git-hooks", cwd=rig.repo)
        (rig.home / ".gitconfig").write_text("[core]\n\thooksPath = app/scripts/git-hooks\n")
        rig.pr_head = rig.push_pr_head(
            "with a hook",
            {
                "app/scripts/git-hooks/post-checkout": hook,
                "app/scripts/git-hooks/reference-transaction": hook,
            },
        )
        rig.set_github_head(rig.pr_head)
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert rig.reviews()[0]["head"] == rig.pr_head
        assert not marker.exists()

    def test_no_hook_of_the_user_s_runs_while_the_review_copy_is_made(self, rig: Rig) -> None:
        # The fetch into the review copy reads the user's git configuration (it
        # reaches GitHub through it), and that configuration names a hooks
        # directory: a fetch updates refs, which runs reference-transaction.
        marker = rig.tmp / "a-user-hook-ran"
        hooks = rig.tmp / "user-hooks"
        hooks.mkdir()
        for name in ("reference-transaction", "post-checkout"):
            (hooks / name).write_text(f"#!/bin/sh\ntouch {marker}\n")
            (hooks / name).chmod(0o755)
        (rig.home / ".gitconfig").write_text(f"[core]\n\thooksPath = {hooks}\n")
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert not marker.exists()

    def test_no_git_filter_runs_on_the_checkout_of_the_pr_head(self, rig: Rig) -> None:
        # The user's global config names a smudge filter, and the PR head asks
        # for it on its files.
        marker = rig.tmp / "the-filter-ran"
        (rig.home / ".gitconfig").write_text(
            f'[filter "pr"]\n\tsmudge = "touch {marker}; cat"\n\tclean = cat\n'
        )
        rig.pr_head = rig.push_pr_head("with a filter", {".gitattributes": "*.py filter=pr\n"})
        rig.set_github_head(rig.pr_head)
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert rig.reviews()[0]["head"] == rig.pr_head
        assert not marker.exists()

    def test_the_review_copy_holds_only_what_the_two_refs_reach(self, rig: Rig) -> None:
        # Work the repository holds and GitHub does not: a blob staged once and
        # dropped, and a local branch's commit.
        dropped = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            input="a credential staged once\n",
            cwd=rig.repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        git("checkout", "-q", "-b", "wip", cwd=rig.repo)
        (rig.repo / "app" / "notes.py").write_text("UNPUBLISHED = 1\n")
        git("add", "-A", cwd=rig.repo)
        git("commit", "-q", "-m", "local only", cwd=rig.repo)
        local = git("rev-parse", "HEAD", cwd=rig.repo)
        rig.configure(mode="hang")
        assert rig.run("1").returncode == 3
        copy = rig.run_dir() / "git"

        def present(sha: str) -> bool:
            out = subprocess.run(
                ["git", "-C", str(copy), "cat-file", "-e", sha],
                capture_output=True,
                env={**os.environ, **GIT_ENV},
            )
            return out.returncode == 0

        assert not (copy / "objects" / "info" / "alternates").exists()
        assert present(rig.pr_head) and present(rig.base_sha)
        assert not present(dropped)
        assert not present(local)

    def test_no_template_directory_is_copied_into_the_review_copy(self, rig: Rig) -> None:
        # The caller's environment names a git template directory holding a file.
        template = rig.tmp / "user-template"
        (template / "info").mkdir(parents=True)
        (template / "info" / "planted").write_text("from the user's template\n")
        rig.configure(mode="hang")
        assert rig.run("1", GIT_TEMPLATE_DIR=str(template)).returncode == 3
        copy = rig.run_dir() / "git"
        assert (copy / "objects").is_dir()
        assert list(copy.rglob("planted")) == []

    def test_nothing_is_fetched_into_the_repository(self, rig: Rig) -> None:
        fetch_head = rig.repo / ".git" / "FETCH_HEAD"
        fetch_head.write_text("the developer's own fetch\n")
        tracking = git("rev-parse", "refs/remotes/origin/main", cwd=rig.repo)
        src = rig.tmp / "src"
        git("checkout", "-q", "-B", "later", rig.base_sha, cwd=src)
        (src / "app" / "later.py").write_text("LATER = 1\n")
        git("add", "-A", cwd=src)
        git("commit", "-q", "-m", "main moves on", cwd=src)
        git("push", "-q", "origin", "HEAD:refs/heads/main", cwd=src)
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert fetch_head.read_text() == "the developer's own fetch\n"
        assert git("rev-parse", "refs/remotes/origin/main", cwd=rig.repo) == tracking

    def stack_pr_on(self, rig: Rig, content: str) -> None:
        """Points the base branch `stack` at main plus one commit."""
        src = rig.tmp / "src"
        git("checkout", "-q", "-B", "stack", rig.base_sha, cwd=src)
        (src / "app" / "stack.py").write_text(content)
        git("add", "-A", cwd=src)
        git("commit", "-q", "-m", f"stack: {content.strip()}", cwd=src)
        git("push", "-q", "-f", "origin", "stack", cwd=src)

    def test_a_base_branch_rewritten_under_its_name_is_reviewed_again(self, rig: Rig) -> None:
        self.stack_pr_on(rig, "STACK = 1\n")
        old_stack = git("rev-parse", "HEAD", cwd=rig.tmp / "src")
        rig.pr_head = rig.push_pr_head("on the stack")
        rig.set_github_head(rig.pr_head)
        rig.set_github_base("stack")
        first = rig.run("60")
        assert first.returncode == 0, first.stdout + first.stderr
        assert f"merge-base={old_stack} " in rig.posts()[0]
        # The base branch is rewritten under its name: the PR's diff now starts
        # at main, and takes in what the old stack commit held.
        self.stack_pr_on(rig, "STACK = 2\n")
        second = rig.run("60")
        assert second.returncode == 0, second.stdout + second.stderr
        assert len(rig.reviews()) == 2
        assert list(rig.run_dir().parent.glob(f"{rig.pr_head}.other-base-*"))
        assert f"merge-base={rig.base_sha} " in rig.posts()[1]

    def test_a_merge_base_that_moves_during_the_review_is_not_labeled(self, rig: Rig) -> None:
        rig.configure(move_merge_base="d" * 40)
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "its base branch was rewritten" in result.stderr
        assert len(rig.posts()) == 1
        assert not rig.labeled()

    def test_a_push_after_the_review_is_not_labeled_by_the_applier(self, rig: Rig) -> None:
        # The head moves after the reviewer's last read of the PR, before the
        # label applier's first: the applier is told the reviewed head.
        (rig.bin / "move_head_on_applier_read.1").write_text("e" * 40)
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "not the reviewed" in result.stderr
        assert len(rig.posts()) == 1
        assert not rig.labeled()

    @pytest.mark.parametrize(
        ("head", "base"), [("a" * 40, "main"), (None, "release")], ids=["head", "base"]
    )
    def test_the_applier_refuses_a_head_or_base_other_than_the_reviewed_one(
        self, rig: Rig, head: str | None, base: str
    ) -> None:
        result = rig.applier("15", head or rig.pr_head, base)
        assert result.returncode == 4, result.stdout + result.stderr
        assert not rig.labeled()

    @pytest.mark.parametrize("args", [(), ("15",)], ids=["bare", "deadline-only"])
    def test_the_applier_is_told_the_reviewed_head_and_base(
        self, rig: Rig, args: tuple[str, ...]
    ) -> None:
        result = rig.applier(*args)
        assert result.returncode == 1
        assert "usage:" in result.stderr
        assert not rig.labeled()
        result = rig.applier("15", rig.pr_head)
        assert result.returncode == 1
        assert not rig.labeled()

    def test_a_retarget_after_the_review_is_not_labeled_by_the_applier(self, rig: Rig) -> None:
        (rig.bin / "move_base_on_applier_read.1").write_text("release")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "against release, not the reviewed" in result.stderr
        assert len(rig.posts()) == 1
        assert not rig.labeled()

    def test_a_retarget_while_the_applier_waits_is_not_labeled(self, rig: Rig) -> None:
        (rig.bin / "move_base_on_applier_read.2").write_text("release")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "to " + rig.pr_head[:8] + " against release" in result.stderr
        assert not rig.labeled()

    def test_a_failed_read_while_the_applier_waits_is_not_an_unmoved_pr(self, rig: Rig) -> None:
        # The PR is retargeted, and the applier's read of it fails: the applier
        # tries again instead of labeling what it could not read.
        (rig.bin / "move_base_on_applier_read.2").write_text("release")
        (rig.bin / "fail_applier_read.2").write_text("")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "to " + rig.pr_head[:8] + " against release" in result.stderr
        assert not rig.labeled()

    def test_a_retarget_while_the_evidence_is_read_is_not_labeled(self, rig: Rig) -> None:
        # The applier reads the PR once more between the evidence and the write.
        (rig.bin / "move_base_on_applier_read.3").write_text("release")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "to " + rig.pr_head[:8] + " against release" in result.stderr
        assert "--method DELETE" not in (rig.bin / "gh.calls").read_text()
        assert not rig.labeled()

    def test_a_label_written_on_a_pr_that_had_moved_is_removed(self, rig: Rig) -> None:
        # The move landed just before the write and shows at the first read
        # after it: the gate run that drops a label on a push is already past,
        # so the applier takes its own back.
        (rig.bin / "move_base_on_applier_read.4").write_text("release")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "GREEN" not in result.stdout
        assert "to " + rig.pr_head[:8] + " against release" in result.stderr
        assert "The label this run wrote is removed" in result.stderr
        assert "--method DELETE" in (rig.bin / "gh.calls").read_text()
        assert not rig.labeled()

    def test_a_timeout_with_the_write_unconfirmed_says_what_to_remove(self, rig: Rig) -> None:
        # The retarget landed just before the write and every read of the PR
        # after it failed: the label sits on a diff nobody considered, and a
        # re-run for the reviewed base refuses at its first read.
        rig.comment(rig.codex_verdict())
        (rig.bin / "move_base_on_applier_read.4").write_text("release")
        for read in (4, 5):
            (rig.bin / f"fail_applier_read.{read}").write_text("")
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 3, result.stdout + result.stderr
        assert "GREEN" not in result.stdout
        assert "remove codex-considered from it by hand" in result.stderr

    def test_a_timeout_with_the_label_confirmed_asks_for_nothing(self, rig: Rig) -> None:
        rig.comment(rig.codex_verdict())
        (rig.bin / "gate_states").write_text("pending\n")
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 3, result.stdout + result.stderr
        assert "by hand" not in result.stderr
        assert rig.labeled()

    def test_a_move_after_the_label_was_confirmed_is_the_gate_s_to_undo(self, rig: Rig) -> None:
        # The PR was read unmoved after the write, then moved: the gate drops
        # the label on that push or retarget. The label on the PR by then may
        # be a later run's, for the new head: the applier removes nothing.
        (rig.bin / "move_base_on_applier_read.5").write_text("release")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "GREEN" not in result.stdout
        assert "to " + rig.pr_head[:8] + " against release" in result.stderr
        assert "--method DELETE" not in (rig.bin / "gh.calls").read_text()

    def test_a_merge_base_moved_as_the_label_was_written_is_removed(self, rig: Rig) -> None:
        # The base grew into the PR's own history: the same head and base name,
        # no event for the gate to act on, and another diff.
        (rig.bin / "move_merge_base_on_applier_read.4").write_text("d" * 40)
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "GREEN" not in result.stdout
        assert "(merge base dddddddd)" in result.stderr
        assert "The label this run wrote is removed" in result.stderr
        assert not rig.labeled()

    def test_a_label_stripped_and_not_put_back_is_not_reported_green(self, rig: Rig) -> None:
        # The label was on the PR, a gate run stripped it, and the read of the
        # PR before the re-add failed. The gate is green all the same (a PR
        # with no Python file is): green with no label is not the applier's
        # success, and the next pass puts the label back.
        rig.comment(rig.codex_verdict())
        (rig.bin / "labels").write_text("codex-considered\n")
        (rig.bin / "gate_states").write_text("pending\nsuccess\n")
        (rig.bin / "strip_label_on_read.2").write_text("")
        (rig.bin / "fail_applier_read.4").write_text("")
        result = rig.applier("60", rig.pr_head, "main")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "re-added once" in result.stderr
        assert rig.labeled()

    def test_a_label_the_applier_did_not_write_is_left_to_the_gate(self, rig: Rig) -> None:
        # It was on the PR before this run; the gate drops it on the move.
        rig.comment(rig.codex_verdict())
        (rig.bin / "labels").write_text("codex-considered\n")
        (rig.bin / "move_base_on_applier_read.2").write_text("release")
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 4, result.stdout + result.stderr
        assert "--method DELETE" not in (rig.bin / "gh.calls").read_text()
        assert rig.labeled()

    def test_the_label_is_found_among_many(self, rig: Rig) -> None:
        # Every page of labels is read, and the name matched whole.
        rig.comment(rig.codex_verdict())
        (rig.bin / "labels").write_text("not-codex-considered\ncodex-considered\n")
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 0, result.stdout + result.stderr
        calls = (rig.bin / "gh.calls").read_text()
        assert "--paginate repos/linguistic76/skuel/issues/" in calls
        assert "labels[]=codex-considered" not in calls

    def test_a_refusal_before_the_launch_leaves_no_attempt_behind(self, rig: Rig) -> None:
        # Nothing ran and the refusal was printed: the next plain run reviews,
        # and a resumed wait has nothing to wait on.
        (rig.bin / "merge_base").write_text("d" * 40)
        assert rig.run("60").returncode == 1
        assert not rig.run_dir().exists()
        resumed = rig.run("60", "--resume")
        assert resumed.returncode == 1
        assert "no review of" in resumed.stderr
        (rig.bin / "merge_base").unlink()
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert len(rig.reviews()) == 1

    def test_a_merge_base_github_does_not_name_is_not_reviewed(self, rig: Rig) -> None:
        (rig.bin / "merge_base").write_text("d" * 40)
        result = rig.run("60")
        assert result.returncode == 1
        assert "not GitHub's merge base" in result.stderr
        assert rig.reviews() == []

    def push_release_branch(self, rig: Rig) -> None:
        git("push", "-q", "origin", f"{rig.base_sha}:refs/heads/release", cwd=rig.tmp / "src")

    def test_a_verdict_for_another_base_is_set_aside_and_the_head_reviewed_again(
        self, rig: Rig
    ) -> None:
        assert rig.run("60").returncode == 0
        self.push_release_branch(rig)
        rig.set_github_base("release")
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "on origin/main, not the PR's from" in result.stdout
        _, second = rig.reviews()
        assert second["argv"][second["argv"].index("--base") + 1] == "origin/release"
        assert list(rig.run_dir().parent.glob(f"{rig.pr_head}.other-base-*"))
        assert f"head={rig.pr_head} base=release merge-base={rig.base_sha} " in rig.posts()[1]

    def test_a_running_review_against_another_base_is_stopped(self, rig: Rig) -> None:
        rig.configure(mode="hang")
        assert rig.run("1").returncode == 3
        old_pid = int((rig.run_dir() / "run.pid").read_text())
        self.push_release_branch(rig)
        rig.set_github_base("release")
        rig.configure(mode="clean")
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "on origin/main (session" in result.stdout
        assert "the PR's diff now starts at" in result.stdout
        assert wait_for(lambda: gone(old_pid))
        assert len(rig.reviews()) == 2

    def test_a_base_that_moves_during_the_review_is_not_labeled(self, rig: Rig) -> None:
        rig.configure(move_base="release")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "base moved to release" in result.stderr
        assert len(rig.posts()) == 1
        assert not rig.labeled()

    def test_a_state_directory_inside_the_repository_is_refused(self, rig: Rig) -> None:
        result = rig.run("60", XDG_STATE_HOME=str(rig.repo / "state"))
        assert result.returncode == 1
        assert "inside the repository" in result.stderr
        assert rig.reviews() == []


# --- what the reviewer may read ---------------------------------------------------


class TestTheLabelNeedsAReviewOfTheHead:
    def test_no_review_on_the_pr_is_not_labeled(self, rig: Rig) -> None:
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert "no reviewer has read" in result.stderr
        assert "coderabbit" in result.stderr
        assert not rig.labeled()

    def test_a_codex_verdict_for_the_head_is_labeled(self, rig: Rig) -> None:
        rig.comment(rig.codex_verdict())
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{rig.pr_head[:8]} read by: codex" in result.stdout
        assert rig.labeled()

    def test_a_codex_verdict_for_an_older_head_is_not_labeled(self, rig: Rig) -> None:
        rig.comment(rig.codex_verdict("e" * 40))
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert not rig.labeled()

    def test_a_codex_verdict_from_another_merge_base_is_not_labeled(self, rig: Rig) -> None:
        # The base branch was rewritten under its name: same head, same base
        # name, another diff. The review script reviews it again; so the label waits.
        rig.comment(codex_verdict_body(rig.pr_head, merge_base="d" * 40))
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert "merge base" in result.stderr
        assert not rig.labeled()

    @pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR"])
    def test_a_verdict_comment_by_someone_outside_the_repository_is_not_labeled(
        self, rig: Rig, association: str
    ) -> None:
        # The repository is public: anyone may comment, and write the marker.
        rig.comment(rig.codex_verdict(), "passer-by", association)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert not rig.labeled()

    def test_a_base_rewritten_while_the_applier_waits_is_not_labeled(self, rig: Rig) -> None:
        # The evidence held when the applier started; the wait for gate runs can
        # last minutes, and the label is written at the end of it.
        rig.comment(rig.codex_verdict())
        (rig.bin / "move_merge_base_on_applier_read.2").write_text("d" * 40)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 4, result.stdout + result.stderr
        assert f"{rig.pr_head[:8]} read by: codex" in result.stdout
        assert "(merge base dddddddd)" in result.stderr
        assert not rig.labeled()

    def test_coderabbit_s_read_from_before_the_base_changed_is_not_labeled(self, rig: Rig) -> None:
        rig.coderabbit_reviewed(rig.pr_head)
        changed = [{"event": "base_ref_changed", "created_at": minutes_ago(0)}]
        (rig.bin / "events.json").write_text(json.dumps(changed))
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert "coderabbit pending" in " ".join(result.stderr.split())
        assert not rig.labeled()

    def test_coderabbit_s_read_from_before_the_base_grew_into_the_pr_is_not_labeled(
        self, rig: Rig
    ) -> None:
        # The base fast-forwarded to a commit in the PR's own history: same
        # head, same base name, no event, and a smaller diff than was read.
        rig.coderabbit_reviewed(rig.pr_head)
        push = {"timestamp": minutes_ago(0), "before": "a" * 40, "after": rig.base_sha}
        (rig.bin / "activity.base.json").write_text(json.dumps([push]))
        (rig.bin / "merge_base_before").write_text("c" * 40)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert "coderabbit pending" in " ".join(result.stderr.split())
        assert not rig.labeled()

    def test_a_base_push_that_left_the_merge_base_alone_does_not_undo_the_read(
        self, rig: Rig
    ) -> None:
        rig.coderabbit_reviewed(rig.pr_head)
        push = {"timestamp": minutes_ago(0), "before": "a" * 40, "after": rig.base_sha}
        (rig.bin / "activity.base.json").write_text(json.dumps([push]))
        (rig.bin / "merge_base_before").write_text(rig.base_sha)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 0, result.stdout + result.stderr
        assert rig.labeled()

    def test_coderabbit_s_read_of_the_head_is_labeled_when_codex_gave_no_verdict(
        self, rig: Rig
    ) -> None:
        rig.coderabbit_reviewed(rig.pr_head)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{rig.pr_head[:8]} read by: coderabbit" in result.stdout
        assert rig.labeled()

    def test_coderabbit_s_read_of_an_older_head_is_not_labeled(self, rig: Rig) -> None:
        rig.coderabbit_reviewed("e" * 40)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert "not " + rig.pr_head[:8] in result.stderr
        assert not rig.labeled()

    @pytest.mark.parametrize("conclusion", ["neutral", "skipped", None])
    def test_a_coderabbit_check_that_did_not_pass_is_not_labeled(
        self, rig: Rig, conclusion: str | None
    ) -> None:
        # Rate limited, paused, still running: the comment naming the head is not a read.
        rig.coderabbit_reviewed(rig.pr_head, conclusion)
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert not rig.labeled()

    def test_a_user_quoting_coderabbit_s_marker_is_not_labeled(self, rig: Rig) -> None:
        rig.coderabbit_reviewed("e" * 40)
        rig.comment(coderabbit_summary_body(rig.pr_head))
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 5, result.stdout + result.stderr
        assert not rig.labeled()

    def test_a_failed_read_of_the_reviews_is_not_labeled(self, rig: Rig) -> None:
        rig.comment(rig.codex_verdict())
        (rig.bin / "fail_evidence_read").write_text("")
        result = rig.applier("15", rig.pr_head, "main")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "could not read which reviewers" in result.stderr
        assert not rig.labeled()


class TestSandbox:
    def test_the_cli_gets_the_deny_profile_and_a_clean_environment(self, rig: Rig) -> None:
        assert rig.run("60").returncode == 0
        (review,) = rig.reviews()
        argv = review["argv"]
        assert "--json" in argv and "-o" in argv
        assert argv[argv.index("--base") + 1] == "origin/main"
        joined = " ".join(argv)
        for expected in (
            f'model="{MODEL}"',
            f'review_model="{MODEL}"',
            f'model_reasoning_effort="{EFFORT}"',
            'default_permissions="skuel_codex_review"',
            '":root"="deny"',
            '":minimal"="read"',
            '":workspace_roots"={"."="read"}',
            f'"{rig.run_dir() / "git"}"="read"',
            'shell_environment_policy.inherit="core"',
            "features.apps=false",
            "--ignore-user-config",
            "--ignore-rules",
        ):
            assert expected in joined, expected
        # The repository's own git directory (its config, its objects) is not granted.
        assert f'"{rig.repo / ".git"}' not in joined
        for forbidden in (
            "--dangerously",
            "--trust",
            "--ephemeral",
            "sandbox_mode",
            "--sandbox",
            "workspace-write",
            "danger-full-access",
        ):
            assert forbidden not in joined, forbidden
        assert "SKUEL_TEST_SECRET" not in review["env"]
        assert not str(review["cwd"]).startswith(str(rig.repo))

    def test_a_denied_path_the_sandbox_can_see_stops_the_launch(self, rig: Rig) -> None:
        (rig.home / ".ssh").mkdir()
        rig.configure(sandbox="leak")
        result = rig.run("60")
        assert result.returncode == 1
        for seen in (
            rig.home / ".ssh",
            rig.repo / ".git" / "config",
            rig.repo / ".git" / "objects",
        ):
            assert f"SEEN {seen}" in result.stderr, seen
        assert rig.reviews() == []

    def test_a_reviewer_offered_connected_app_tools_is_no_verdict(self, rig: Rig) -> None:
        rig.configure(mode="apps")
        result = rig.run("60")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "connected-app or MCP tools (mcp__codex_apps__github" in result.stderr
        assert rig.posts() == []

    def test_a_relative_path_entry_cannot_run_the_pr_s_programs(self, rig: Rig) -> None:
        # An empty PATH entry is the working directory, and the review's working
        # directory is the PR's checkout, which carries programs of those names.
        marker = rig.tmp / "a-pr-program-ran"
        program = f"#!/bin/sh\ntouch {marker}\n"
        rig.pr_head = rig.push_pr_head(
            "with programs", {name: program for name in ("env", "codex", "mv")}
        )
        rig.set_github_head(rig.pr_head)
        result = rig.run("60", PATH=f":{rig.bin}:/usr/bin:/bin")
        assert result.returncode == 0, result.stdout + result.stderr
        assert not marker.exists()
        assert len(rig.posts()) == 1

    @pytest.mark.parametrize(
        ("sandbox", "named"), [("blind", "cannot read"), ("fail", "could not be checked")]
    )
    def test_a_sandbox_check_that_proves_nothing_stops_the_launch(
        self, rig: Rig, sandbox: str, named: str
    ) -> None:
        rig.configure(sandbox=sandbox)
        result = rig.run("60")
        assert result.returncode == 1
        assert named in result.stderr
        assert rig.reviews() == []


# --- the record --------------------------------------------------------------------


class TestRecord:
    def test_usage_windows_are_printed_before_and_after(self, rig: Rig) -> None:
        old = rig.codex_home / "sessions" / "2026" / "12" / "05"
        old.mkdir(parents=True)
        limits = {
            "primary": {"used_percent": 12.0, "resets_at": 1796560129},
            "secondary": {"used_percent": 9.0, "resets_at": 1796891801},
        }
        (old / "rollout-2026-12-05T00-00-00-old.jsonl").write_text(
            json.dumps(
                {"timestamp": "2026-12-05T08:00:00Z", "payload": {"rate_limits": limits}},
                separators=(",", ":"),
            )
            + "\n"
        )
        result = rig.run("60")
        assert (
            "usage (last known, recorded 2026-12-05T08:00:00Z): 5-hour window 12.0% used"
            in result.stdout
        )
        assert "resets 2026-12-06T12:28:49Z" in result.stdout
        assert (
            "usage (after this review, recorded 2026-12-06T09:00:00.000Z): 5-hour window 41.0% used"
            in result.stdout
        )
        assert "weekly 22.0% used, resets 2026-12-10T08:36:41Z" in result.stdout

    def test_usage_windows_are_printed_after_a_refused_attempt(self, rig: Rig) -> None:
        rig.configure(mode="fail")
        result = rig.run("60")
        assert result.returncode == 1
        assert (
            "usage (after this attempt, recorded 2026-12-06T09:00:00.000Z): 5-hour window 41.0% used"
            in result.stdout
        )

    def test_the_state_directory_is_the_user_s_alone(self, rig: Rig) -> None:
        root = rig.state / "skuel" / "codex-review"
        (root / f"pr-{PR}").mkdir(parents=True)
        root.chmod(0o755)
        (root / f"pr-{PR}").chmod(0o775)
        result = subprocess.run(
            ["bash", "-c", 'umask 022; exec bash "$0" "$@"', str(rig.script), PR, "60"],
            cwd=rig.repo,
            capture_output=True,
            text=True,
            timeout=60,
            env=rig.env(),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        for path, mode in (
            (root, 0o700),
            (root / f"pr-{PR}", 0o700),
            (rig.run_dir(), 0o700),
            (rig.run_dir() / "verdict.json", 0o600),
            (rig.run_dir() / "events.jsonl", 0o600),
            (rig.run_dir() / "comment.md", 0o600),
        ):
            assert stat.S_IMODE(path.stat().st_mode) == mode, path

    def test_the_comment_carries_no_path_home_email_token_or_mention(self, rig: Rig) -> None:
        tree = rig.run_dir() / "tree"
        rig.configure(
            explanation=f"See {tree}/app/x.py and {rig.home}/notes; mail ops@example.com.",
            findings=[
                {
                    **FINDING,
                    "title": "[P2] The docs still say to post @codex review",
                    "body": f"Token ghp_{'a' * 36} sits in {tree}/app/x.py, copied from "
                    f"{rig.home}/.netrc; ask @some-maintainer.",
                }
            ],
        )
        assert rig.run("60").returncode == 2
        (body,) = rig.posts()
        for leaked in (str(rig.tmp), str(rig.home), "ops@example.com", "ghp_", "@codex", "@some"):
            assert leaked not in body, leaked
        assert (
            "`app/x.py:1`" in body
            and "<email>" in body
            and "<token>" in body
            and "~/.netrc" in body
            and "@\u200bcodex review" in body
        )

    def test_a_comment_over_the_cap_is_trimmed_and_says_so(self, rig: Rig) -> None:
        many = [{**FINDING, "title": f"[P3] Finding {i}", "body": "x" * 3000} for i in range(40)]
        rig.configure(findings=many)
        assert rig.run("60").returncode == 2
        (body,) = rig.posts()
        assert len(body) <= 65536
        assert "finding bodies are left out to fit the comment limit" in body
        assert "[P3] Finding 39" in body


# --- the script's shape -------------------------------------------------------------


class TestScriptShape:
    def test_model_and_effort_are_named_once(self) -> None:
        source = (SCRIPTS / "request_codex_review.sh").read_text()
        assert source.count(MODEL) == 1
        assert source.count(f"CODEX_REVIEW_EFFORT:-{EFFORT}}}") == 1

    def test_sourcing_the_script_runs_nothing(self, rig: Rig) -> None:
        result = subprocess.run(
            [
                "bash",
                "-c",
                f"source {rig.repo / 'app' / 'scripts' / 'request_codex_review.sh'} {PR}; echo sourced",
            ],
            capture_output=True,
            text=True,
            env=rig.env(),
        )
        assert result.stdout.strip() == "sourced"
        assert rig.calls() == []
        assert not (rig.bin / "gh.calls").exists()
