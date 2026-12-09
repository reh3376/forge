"""The checks before a push, run on the commit that is pushed (BACKLOG FB-359).

``make prepush`` refuses first (the wrong branch, a tree that is not committed, a remote that
holds commits this branch lacks, an open pull request), then runs what CI runs, on the commit
itself, and records that commit. ``make push`` reads the refusals again at that moment,
refuses unless the recorded commit is the one being pushed, and pushes.

Two mistakes of 2026-11-29 are what it is for: the suite was run before the commit whose
history it reads, and a push was attempted to a pull request the owner had approved.

A refusal is the default. What cannot be read (the remote, GitHub) is a refusal, never a pass.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

REPO = Path(__file__).resolve().parents[1]
DEVELOPMENT_BRANCH = "reh3376_dev01"  # the same name as tests/branches.py; a test holds them equal
EXCEPTION = "FORGE_PUSH_TO_OPEN_PR"
STAMP = "forge-prepush-passed"

#: What CI's hub-python job runs, the tutorial's checks and the secrets scan, in this order.
#: First the Python the checks run on is printed: CI runs one version and this machine
#: another, and the canonical form of a governed document must give the same bytes on
#: both (the admission record's section 13), so the version a push was proved on is shown.
CHECKS: tuple[tuple[str, ...], ...] = (
    ("uv", "run", "python", "--version"),
    ("uv", "run", "ruff", "check", "."),
    ("uv", "run", "ruff", "format", "--check", "."),
    ("uv", "run", "pytest", "-q", "-rsx", "-p", "no:cacheprovider"),
    ("uv", "run", "forge", "governance", "check"),
    ("make", "verify-tutorial-embed", "check-tutorial-build"),
    ("gitleaks", "git", "--log-opts=origin/main..HEAD", "--no-banner", "--exit-code", "1"),
)


@dataclass(frozen=True)
class PullRequest:
    number: int
    approved: bool
    failing: bool  # a check of it has failed


@dataclass(frozen=True)
class State:
    """What a push depends on, read at one moment. ``None`` means it could not be read."""

    branch: str
    dirty: bool
    head: str
    behind_branch: int | None  # commits on the remote development branch that HEAD lacks
    behind_main: int | None
    pull_requests: tuple[PullRequest, ...] | None  # open, from the development branch


def refusals(
    state: State, *, exception: int | None = None, pushing: bool = False, passed: str | None = None
) -> list[str]:
    """Every reason not to go on. An empty list is the only go-ahead.

    ``exception`` is the pull request number the owner allowed a correcting push to
    (CLAUDE.md, step 6). ``passed`` is the commit the checks last passed on.
    """
    out: list[str] = []
    if state.branch != DEVELOPMENT_BRANCH:
        out.append(f"on branch '{state.branch}': a push goes from '{DEVELOPMENT_BRANCH}'")
    if state.dirty:
        out.append("tracked files are changed and not committed: the checks run on a commit")
    if state.behind_branch is None or state.behind_main is None:
        out.append("the remote could not be read (fetch failed or a branch is missing)")
    else:
        if state.behind_branch:
            out.append(
                f"origin/{DEVELOPMENT_BRANCH} holds {state.behind_branch} commit(s) this branch "
                "lacks (the branch was updated elsewhere): bring them in first"
            )
        if state.behind_main:
            out.append(f"main holds {state.behind_main} commit(s) this branch lacks: sync first")
    out += _pull_request_refusals(state.pull_requests, exception)
    if pushing and passed != state.head:
        out.append(
            f"the checks have not passed on this commit ({state.head[:8]}; last passed on "
            f"{passed[:8] if passed else 'none'}): run 'make prepush'"
        )
    return out


def _pull_request_refusals(
    found: tuple[PullRequest, ...] | None, exception: int | None
) -> list[str]:
    if found is None:
        return ["the pull request's state could not be read from GitHub"]
    if len(found) > 1:
        return [f"{len(found)} pull requests are open from the branch: {[p.number for p in found]}"]
    if not found:
        if exception is not None:
            return [f"{EXCEPTION}={exception} is set and no pull request is open: unset it"]
        return []
    pr = found[0]
    if pr.approved:  # nothing overrides this one
        return [f"pull request {pr.number} is approved: a push would dismiss the approval"]
    if exception is None:
        return [
            f"pull request {pr.number} is open: never push while it is open (CLAUDE.md, step 6). "
            f"On the owner's word, for one not approved and failing: {EXCEPTION}={pr.number}"
        ]
    if exception != pr.number:
        return [f"{EXCEPTION}={exception} names another pull request; {pr.number} is the open one"]
    if not pr.failing:
        return [f"pull request {pr.number} is not failing: the exception is for a correcting push"]
    return []


# ---- reading the state ----------------------------------------------------------------------

if TYPE_CHECKING:
    Run = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def _run_in(repo: Path) -> Run:
    def run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(list(command), cwd=repo, capture_output=True, text=True, check=False)

    return run


def pull_requests_from(answer: str) -> tuple[PullRequest, ...]:
    """``gh pr list --json number,reviewDecision,statusCheckRollup`` output, as pull requests."""
    failed = {"FAILURE", "ERROR", "TIMED_OUT"}
    return tuple(
        PullRequest(
            number=int(item["number"]),
            approved=item.get("reviewDecision") == "APPROVED",
            failing=any(
                (check.get("conclusion") or check.get("state")) in failed
                for check in item.get("statusCheckRollup") or []
            ),
        )
        for item in json.loads(answer)
    )


def read_state(run: Run) -> State:
    def git(*args: str) -> str | None:
        done = run(["git", *args])
        return done.stdout.strip() if done.returncode == 0 else None

    def behind(ref: str) -> int | None:
        count = git("rev-list", "--count", f"HEAD..{ref}") if fetched else None
        return int(count) if count is not None and count.isdigit() else None

    fetched = run(["git", "fetch", "origin", "--prune", "--quiet"]).returncode == 0
    listed = run(
        [
            "gh",
            "pr",
            "list",
            "--state",
            "open",
            "--head",
            DEVELOPMENT_BRANCH,
            "--json",
            "number,reviewDecision,statusCheckRollup",
        ]
    )
    try:
        found = pull_requests_from(listed.stdout) if listed.returncode == 0 else None
    except (ValueError, KeyError, TypeError):
        found = None
    return State(
        branch=git("rev-parse", "--abbrev-ref", "HEAD") or "?",
        dirty=bool(git("status", "--porcelain", "--untracked-files=no") or ""),
        head=git("rev-parse", "HEAD") or "?",
        behind_branch=behind(f"origin/{DEVELOPMENT_BRANCH}"),
        behind_main=behind("origin/main"),
        pull_requests=found,
    )


def _stamp(run: Run, repo: Path) -> Path:
    path = Path(run(["git", "rev-parse", "--git-path", STAMP]).stdout.strip())
    return path if path.is_absolute() else repo / path


def exception_from(environment: dict[str, str]) -> int | None:
    value = environment.get(EXCEPTION, "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise SystemExit(f"{EXCEPTION}={value!r} is not a pull request number")
    return int(value)


# ---- the two commands -------------------------------------------------------------------------


def check(
    repo: Path = REPO,
    *,
    checks: Sequence[Sequence[str]] = CHECKS,
    environment: dict[str, str] | None = None,
    run: Run | None = None,
) -> int:
    """``make prepush``: refuse, or run every check on the commit and record it."""
    run = run or _run_in(repo)
    stamp = _stamp(run, repo)
    stamp.unlink(missing_ok=True)  # nothing is recorded until every check has passed
    state = read_state(run)
    found = refusals(state, exception=exception_from(_or_process(environment)))
    if found:
        return _refused(found)
    for command in checks:
        print(f"prepush: {' '.join(command)}", flush=True)
        try:
            done = subprocess.run(list(command), cwd=repo, check=False)
        except FileNotFoundError:
            print(
                f"prepush: '{command[0]}' is not installed: that check was not run", file=sys.stderr
            )
            return 1
        if done.returncode != 0:
            print(f"prepush: failed: {' '.join(command)}", file=sys.stderr)
            return 1
    after = read_state(run)
    if after.dirty or after.head != state.head:
        print(
            "prepush: the tree changed while the checks ran: commit and run again", file=sys.stderr
        )
        return 1
    stamp.write_text(state.head + "\n", encoding="utf-8")
    print(f"prepush: every check passed on {state.head[:8]}. Push with 'make push'.")
    return 0


def push(
    repo: Path = REPO, *, environment: dict[str, str] | None = None, run: Run | None = None
) -> int:
    """``make push``: read the refusals again, now, and push the commit the checks passed on."""
    run = run or _run_in(repo)
    stamp = _stamp(run, repo)
    passed = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else None
    state = read_state(run)
    found = refusals(
        state, exception=exception_from(_or_process(environment)), pushing=True, passed=passed
    )
    if found:
        return _refused(found)
    done = run(["git", "push", "origin", f"HEAD:{DEVELOPMENT_BRANCH}"])
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def _or_process(environment: dict[str, str] | None) -> dict[str, str]:
    return dict(os.environ) if environment is None else environment


def _refused(found: list[str]) -> int:
    print("REFUSED:", file=sys.stderr)
    for reason in found:
        print(f"  - {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    commands = {"check": check, "push": push}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        raise SystemExit("usage: python scripts/prepush.py check | push")
    sys.exit(commands[sys.argv[1]]())
