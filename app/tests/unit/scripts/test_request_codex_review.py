"""Tests for scripts/request_codex_review.sh — one Codex CLI review per PR head.

What these hold
---------------
1. A label needs a verdict the script READ: the verdict is the CLI's session
   record (`ExitedReviewMode.review_output`), checked against the model, effort,
   target and sandbox the script asked for. A run that exits non-zero, prints
   nothing, never reaches a verdict, records an unrecognised verdict, the wrong
   target, the wrong effort or the wrong sandbox is exit 1, nothing posted.
2. One review per head: a running review is waited on, never launched twice; a
   verdict already read is posted once; `--resume` never launches; a plain run
   launches again only after an attempt that left no verdict (kept aside).
3. The review reads only what it must: the CLI runs under a clean environment,
   with a permissions profile that denies the file system's root and reads the
   worktree, its git directory and the platform's tools; the script refuses to
   launch when its sandbox check can see a denied path or cannot read the
   worktree's history.
4. What is reviewed is the PR's fetched head, in a worktree outside the
   repository, whatever the repository's own checkout holds; the worktree is
   removed once the run is read.
5. The posted comment is built from the record, names its head, model and
   effort in a marker the Codex Review Gate reads, and carries no absolute path,
   home directory, email address or token.

Approach: each test builds a throwaway "origin" (a bare repository holding
`main` and `refs/pull/7/head`) and a clone of it; the real scripts are copied
into the clone's `app/scripts/`. Stub `codex` and `gh` executables on PATH
answer as the real ones do in the shapes measured on the CLI (0.174.0) and the
GitHub API. The stub `codex` is configured through a file beside it, because
the script runs the CLI under `env -i`. Neither stub reaches a network.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import pytest

APP_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = APP_ROOT / "scripts"
PR = "7"
MODEL = "gpt-6.2-astra"
EFFORT = "max"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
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
child_lines = [
    {"type": "session_meta", "payload": {"id": child, "parent_thread_id": thread,
                                         "source": {"subagent": "review"}}},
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
# Stub gh: the PR read, the comments, the label and the gate status, as the API answers.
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
head=$(<"$BIN/head")
if [[ "$path" == user ]]; then
  echo someone
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/pulls/[0-9]+$ ]]; then
  if [[ "$jq_arg" == *@tsv* ]]; then printf '%s\t%s\tmain\n' "${STUB_PR_STATE:-open}" "$head"
  else echo "$head"; fi
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/issues/[0-9]+/comments ]]; then
  mkdir -p "$BIN/posts"
  if [[ "$method" == POST ]]; then
    n=$(( $(find "$BIN/posts" -name '*.md' | wc -l) + 1 ))
    jq -j .body "$input" > "$BIN/posts/$n.md"
    echo "https://example.invalid/comment/$n"
  elif [[ "$jq_arg" =~ (\<!--\ codex-cli-review\ head=[0-9a-f]+\ ) ]]; then
    for post in "$BIN"/posts/*.md; do
      [[ -f "$post" ]] && grep -q -F -- "${BASH_REMATCH[1]}" "$post" \
        && echo "https://example.invalid/comment/$(basename "$post" .md)"
    done
  fi
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/issues/[0-9]+/labels$ ]]; then
  if [[ -n "$field" ]]; then echo codex-considered > "$BIN/labels"; echo codex-considered
  else cat "$BIN/labels" 2>/dev/null; fi
elif [[ "$path" == *actions/runs* ]]; then
  echo 0
elif [[ "$path" =~ ^repos/[^/]+/[^/]+/commits/[0-9a-f]+/status$ ]]; then
  if [[ -f "$BIN/labels" ]]; then echo success; else echo failure; fi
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
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "max"}],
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

    def configure(self, **conf: object) -> None:
        current = json.loads((self.bin / "codex.json").read_text())
        current.update(conf)
        (self.bin / "codex.json").write_text(json.dumps(current))

    def set_github_head(self, sha: str) -> None:
        (self.bin / "head").write_text(sha)

    def env(self, **extra: str) -> dict[str, str]:
        return {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "CODEX_HOME": str(self.codex_home),
            "CODEX_POLL_INTERVAL": "1",
            "LANG": "C.UTF-8",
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
        posts = self.bin / "posts"
        return [p.read_text() for p in sorted(posts.iterdir())] if posts.exists() else []

    def labeled(self) -> bool:
        return (self.bin / "labels").exists()

    def run_dir(self, sha: str | None = None) -> Path:
        return self.state / "skuel" / "codex-review" / f"pr-{PR}" / (sha or self.pr_head)

    def worktrees(self) -> list[str]:
        out = git("worktree", "list", "--porcelain", cwd=self.repo)
        return [line.split(" ", 1)[1] for line in out.splitlines() if line.startswith("worktree ")]

    def release(self) -> None:
        (self.bin / "release").write_text("")

    def push_pr_head(self, message: str) -> str:
        (self.tmp / "src" / "app" / "x.py").write_text(f"VALUE = {message!r}\n")
        git("commit", "-q", "-am", message, cwd=self.tmp / "src")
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
    repo = tmp_path / "repo"
    git("clone", "-q", str(origin), str(repo), cwd=tmp_path)
    (repo / "app" / "scripts").mkdir(parents=True)
    for name in ("request_codex_review.sh", "apply_codex_considered.sh"):
        shutil.copy(SCRIPTS / name, repo / "app" / "scripts" / name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("codex", CODEX_STUB), ("gh", GH_STUB)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (bin_dir / "codex.json").write_text(json.dumps({"catalog": CATALOG, "mode": "clean"}))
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


# --- verdicts ---------------------------------------------------------------


class TestVerdicts:
    def test_clean_verdict_is_posted_once_and_labeled(self, rig: Rig) -> None:
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        posts = rig.posts()
        assert len(posts) == 1
        body = posts[0]
        assert body.startswith(
            f"<!-- codex-cli-review head={rig.pr_head} model={MODEL} effort={EFFORT} verdict=clean findings=0 -->"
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
        assert "verdict=findings findings=1 -->" in body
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

    @pytest.mark.parametrize(
        ("catalog", "named"),
        [
            (
                {
                    "models": [
                        {"slug": "gpt-other", "supported_reasoning_levels": [{"effort": "max"}]}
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

    def test_a_run_that_died_without_an_exit_status_is_no_verdict(self, rig: Rig) -> None:
        rig.configure(mode="hang")
        assert rig.run("1").returncode == 3
        pid = int((rig.run_dir() / "run.pid").read_text())
        os.killpg(pid, signal.SIGKILL)
        assert wait_for(lambda: not Path(f"/proc/{pid}").exists())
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
        assert wait_for(lambda: not Path(f"/proc/{old_pid}").exists())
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

    def test_a_worktree_left_by_a_crashed_attempt_is_cleaned(self, rig: Rig) -> None:
        stale = rig.run_dir() / "tree"
        stale.parent.mkdir(parents=True)
        git("fetch", "-q", "origin", f"refs/pull/{PR}/head", cwd=rig.repo)
        git("worktree", "add", "-q", "--detach", str(stale), rig.pr_head, cwd=rig.repo)
        result = rig.run("60")
        assert result.returncode == 0, result.stdout + result.stderr
        assert rig.worktrees() == [str(rig.repo)]

    def test_a_state_directory_inside_the_repository_is_refused(self, rig: Rig) -> None:
        result = rig.run("60", XDG_STATE_HOME=str(rig.repo / "state"))
        assert result.returncode == 1
        assert "inside the repository" in result.stderr
        assert rig.reviews() == []


# --- what the reviewer may read ---------------------------------------------------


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
            f'"{rig.repo / ".git"}"="read"',
            'shell_environment_policy.inherit="core"',
        ):
            assert expected in joined, expected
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
        assert f"SEEN {rig.home / '.ssh'}" in result.stderr
        assert rig.reviews() == []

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
