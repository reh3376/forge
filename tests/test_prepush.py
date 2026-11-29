"""The checks before a push (``scripts/prepush.py``, BACKLOG FB-359).

The promise: a push made with ``make push`` never goes to an approved pull request, never
goes while one is open (but for the owner's exception), never leaves from a tree that is not
committed or a branch that lacks what the remote holds, and always carries the commit the
checks passed on. ``refusals`` decides all of it and is checked over every combination of
its inputs against a statement written separately. The rest reads a real repository.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.branches import DEVELOPMENT_BRANCH

if TYPE_CHECKING:
    from collections.abc import Sequence

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("prepush", REPO / "scripts" / "prepush.py")
assert _spec is not None and _spec.loader is not None
prepush = importlib.util.module_from_spec(_spec)
sys.modules["prepush"] = prepush
_spec.loader.exec_module(prepush)

PR = prepush.PullRequest
HEAD = "a" * 40


def test_the_branch_is_named_once() -> None:
    assert prepush.DEVELOPMENT_BRANCH == DEVELOPMENT_BRANCH


def test_it_runs_what_ci_runs() -> None:
    """Every command of CI's hub-python job, bar the installs, is one of the checks."""
    workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = workflow[workflow.index("\n  hub-python:") :]
    job = job[: re.search(r"\n  [a-z][a-z-]*:\n", job[1:]).start() + 1]
    in_ci = {
        tuple(line.split()[:3] if line.startswith("forge") else line.split()[:2])
        for line in re.findall(r"run: \.venv/bin/(.+)", job)
    }
    ours = {
        tuple(c[2:5] if c[2] == "forge" else c[2:4])
        for c in prepush.CHECKS
        if c[:2] == ("uv", "run")
    }
    ours = {tuple(part for part in c if not part.startswith("-")) for c in ours}
    in_ci = {tuple(part for part in c if not part.startswith("-")) for c in in_ci}
    assert in_ci, "no command was read from the hub-python job"
    assert in_ci <= ours, f"CI runs {sorted(in_ci - ours)} and the checks before a push do not"


# ---- the rule, over every combination of its inputs -------------------------------------------

BRANCHES = (DEVELOPMENT_BRANCH, "main", "dependabot/uv/python-minor-patch")
BEHIND = (0, 2, None)
PULL_REQUESTS = (
    None,  # GitHub could not be read
    (),
    (PR(7, approved=False, failing=False),),
    (PR(7, approved=False, failing=True),),
    (PR(7, approved=True, failing=False),),
    (PR(7, approved=True, failing=True),),
    (PR(7, approved=False, failing=True), PR(8, approved=False, failing=True)),
)
EXCEPTIONS = (None, 7, 8)
PASSED = (HEAD, "b" * 40, None)
EVERY = tuple(
    itertools.product(
        BRANCHES, (False, True), BEHIND, BEHIND, PULL_REQUESTS, EXCEPTIONS, (False, True), PASSED
    )
)


def may_go(branch, dirty, behind_branch, behind_main, found, exception, pushing, passed) -> bool:
    """The promise, stated without the function under test."""
    if branch != DEVELOPMENT_BRANCH or dirty or behind_branch != 0 or behind_main != 0:
        return False
    if found is None or len(found) > 1:
        return False
    if found:
        (pr,) = found
        if pr.approved or not pr.failing or exception != pr.number:
            return False
    elif exception is not None:
        return False
    return not pushing or passed == HEAD


def disagreements(rule) -> list[tuple]:
    out = []
    for case in EVERY:
        branch, dirty, behind_branch, behind_main, found, exception, pushing, passed = case
        state = prepush.State(branch, dirty, HEAD, behind_branch, behind_main, found)
        said = rule(state, exception=exception, pushing=pushing, passed=passed)
        if (not said) != may_go(*case):
            out.append(case)
    return out


def test_the_rule_keeps_the_promise_in_every_case() -> None:
    assert len(EVERY) == 6804
    assert disagreements(prepush.refusals) == []
    assert sum(may_go(*case) for case in EVERY) == 8  # few ways through, and each is meant


def test_an_approved_pull_request_is_never_pushed_to() -> None:
    for case in EVERY:
        branch, dirty, behind_branch, behind_main, found, exception, pushing, passed = case
        if found and any(pr.approved for pr in found):
            state = prepush.State(branch, dirty, HEAD, behind_branch, behind_main, found)
            said = prepush.refusals(state, exception=exception, pushing=pushing, passed=passed)
            assert said, case


def _lets_the_exception_override_an_approval(state, *, exception, pushing, passed):
    found = state.pull_requests
    if found and len(found) == 1 and found[0].approved and exception == found[0].number:
        return []
    return prepush.refusals(state, exception=exception, pushing=pushing, passed=passed)


def _pushes_a_commit_that_was_not_checked(state, *, exception, pushing, passed):
    return prepush.refusals(state, exception=exception, pushing=False, passed=passed)


def _takes_what_it_cannot_read_as_fine(state, *, exception, pushing, passed):
    readable = prepush.State(
        state.branch, state.dirty, state.head, state.behind_branch or 0, state.behind_main or 0,
        state.pull_requests or (),
    )  # fmt: skip
    return prepush.refusals(readable, exception=exception, pushing=pushing, passed=passed)


@pytest.mark.parametrize(
    "broken",
    [
        lambda state, **_: [],
        _lets_the_exception_override_an_approval,
        _pushes_a_commit_that_was_not_checked,
        _takes_what_it_cannot_read_as_fine,
    ],
    ids=["refuses nothing", "exception over approval", "unchecked commit", "unread is fine"],
)
def test_a_rule_that_breaks_the_promise_is_caught(broken) -> None:
    assert disagreements(broken), "the check cannot fail"


def test_a_refusal_says_what_to_do() -> None:
    open_pr = prepush.State(DEVELOPMENT_BRANCH, False, HEAD, 0, 0, (PR(7, False, True),))
    (reason,) = prepush.refusals(open_pr)
    assert "never push while it is open" in reason and "FORGE_PUSH_TO_OPEN_PR=7" in reason
    approved = prepush.State(DEVELOPMENT_BRANCH, False, HEAD, 0, 0, (PR(7, True, True),))
    assert prepush.refusals(approved, exception=7) == [
        "pull request 7 is approved: a push would dismiss the approval"
    ]
    stale = prepush.State(DEVELOPMENT_BRANCH, False, HEAD, 0, 0, ())
    (reason,) = prepush.refusals(stale, pushing=True, passed="b" * 40)
    assert "run 'make prepush'" in reason


def test_what_github_says_is_read_as_pull_requests() -> None:
    rollup = [
        {"conclusion": "SUCCESS"},
        {"conclusion": "FAILURE"},
        {"conclusion": "ACTION_REQUIRED"},
    ]
    answer = json.dumps(
        [
            {"number": 208, "reviewDecision": "REVIEW_REQUIRED", "statusCheckRollup": rollup},
            {
                "number": 209,
                "reviewDecision": "APPROVED",
                "statusCheckRollup": [{"state": "SUCCESS"}],
            },
            {"number": 210, "reviewDecision": "", "statusCheckRollup": None},
        ]
    )
    assert prepush.pull_requests_from(answer) == (
        PR(208, False, True),
        PR(209, True, False),
        PR(210, False, False),
    )
    assert prepush.pull_requests_from("[]") == ()


def test_the_exception_is_a_pull_request_number() -> None:
    assert prepush.exception_from({}) is None
    assert prepush.exception_from({"FORGE_PUSH_TO_OPEN_PR": " 208 "}) == 208
    with pytest.raises(SystemExit, match="not a pull request number"):
        prepush.exception_from({"FORGE_PUSH_TO_OPEN_PR": "yes"})


# ---- on a real repository -----------------------------------------------------------------------

QUIET = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


class Checkout:
    """A clone of a scratch origin, with what GitHub would answer supplied by the test."""

    def __init__(self, root: Path) -> None:
        self.origin, self.work, self.other = root / "origin.git", root / "work", root / "other"
        self.github: str | None = "[]"  # None: GitHub cannot be reached
        self._git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self._git(root, "clone", "-q", str(self.origin), str(self.work))
        self.commit("first", branch="main")
        self._git(self.work, "push", "-q", "origin", "main")
        self._git(self.work, "checkout", "-q", "-b", DEVELOPMENT_BRANCH)
        self.commit("work")
        self._git(self.work, "push", "-q", "origin", DEVELOPMENT_BRANCH)

    @staticmethod
    def _git(where: Path, *args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=where, env=QUIET, capture_output=True, text=True, check=True
        )
        return done.stdout.strip()

    def commit(self, text: str, branch: str | None = None) -> str:
        (self.work / "file.txt").write_text(text, encoding="utf-8")
        self._git(self.work, "add", "file.txt")
        self._git(self.work, "commit", "-q", "-m", text)
        return self._git(self.work, "rev-parse", "HEAD")

    def someone_else_pushes_to(self, branch: str) -> None:
        if not self.other.exists():
            self._git(self.other.parent, "clone", "-q", str(self.origin), str(self.other))
        self._git(self.other, "checkout", "-q", branch)
        self._git(self.other, "pull", "-q", "origin", branch)
        (self.other / "theirs.txt").write_text(branch, encoding="utf-8")
        self._git(self.other, "add", "theirs.txt")
        self._git(self.other, "commit", "-q", "-m", "theirs")
        self._git(self.other, "push", "-q", "origin", branch)

    def run(self, command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if command[0] == "gh":
            code = 1 if self.github is None else 0
            return subprocess.CompletedProcess(list(command), code, self.github or "", "")
        return subprocess.run(
            list(command), cwd=self.work, env=QUIET, capture_output=True, text=True, check=False
        )

    @property
    def stamp(self) -> Path:
        return self.work / ".git" / prepush.STAMP

    def on_the_remote(self) -> str:
        return self._git(self.origin, "rev-parse", DEVELOPMENT_BRANCH)


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    return Checkout(tmp_path)


def checked(checkout: Checkout, *checks: tuple[str, ...]) -> int:
    """``make prepush`` in that checkout, with these commands as its checks."""
    return prepush.check(checkout.work, checks=list(checks), run=checkout.run, environment={})


def pushed(checkout: Checkout, exception: str | None = None) -> int:
    """``make push`` in that checkout, with the owner's exception when one is given."""
    environment = {} if exception is None else {"FORGE_PUSH_TO_OPEN_PR": exception}
    return prepush.push(checkout.work, run=checkout.run, environment=environment)


def test_a_committed_branch_level_with_its_remote_may_go(checkout: Checkout) -> None:
    state = prepush.read_state(checkout.run)
    assert (state.branch, state.dirty, state.behind_branch, state.behind_main) == (
        DEVELOPMENT_BRANCH, False, 0, 0,
    )  # fmt: skip
    assert state.pull_requests == () and prepush.refusals(state) == []


def test_what_is_read_from_the_repository(checkout: Checkout) -> None:
    (checkout.work / "file.txt").write_text("changed, not committed", encoding="utf-8")
    assert prepush.read_state(checkout.run).dirty
    checkout._git(checkout.work, "checkout", "-q", "--", "file.txt")
    (checkout.work / "untracked.txt").write_text("a local file", encoding="utf-8")
    assert not prepush.read_state(checkout.run).dirty  # the owner's untracked files do not count
    checkout.someone_else_pushes_to(DEVELOPMENT_BRANCH)  # the owner clicked "Update branch"
    assert prepush.read_state(checkout.run).behind_branch == 1
    checkout.someone_else_pushes_to("main")  # a pull request was merged
    assert prepush.read_state(checkout.run).behind_main == 1


def test_what_cannot_be_read_is_a_refusal(checkout: Checkout) -> None:
    checkout.github = None
    assert prepush.read_state(checkout.run).pull_requests is None
    checkout.github = "not json"
    state = prepush.read_state(checkout.run)
    assert state.pull_requests is None
    assert prepush.refusals(state) == ["the pull request's state could not be read from GitHub"]
    checkout.github = "[]"
    checkout._git(checkout.work, "remote", "set-url", "origin", str(checkout.origin) + ".gone")
    state = prepush.read_state(checkout.run)
    assert (state.behind_branch, state.behind_main) == (None, None)
    assert prepush.refusals(state) == [
        "the remote could not be read (fetch failed or a branch is missing)"
    ]


def test_the_checks_record_the_commit_only_when_all_pass(checkout: Checkout) -> None:
    head = checkout.commit("more work")
    assert checked(checkout, ("git", "status"), ("false",)) == 1
    assert not checkout.stamp.exists()
    assert checked(checkout, ("no-such-program",)) == 1
    assert not checkout.stamp.exists()
    assert checked(checkout, ("git", "status")) == 0
    assert checkout.stamp.read_text(encoding="utf-8").strip() == head
    # a later failure takes the record away again
    assert checked(checkout, ("false",)) == 1
    assert not checkout.stamp.exists()


def test_no_check_is_run_while_a_pull_request_is_open(checkout: Checkout, capsys) -> None:
    checkout.github = '[{"number": 7, "reviewDecision": "APPROVED", "statusCheckRollup": []}]'
    ran = checkout.work / "ran.txt"
    code = checked(checkout, ("touch", str(ran)))
    assert code == 1 and not ran.exists()
    assert "pull request 7 is approved" in capsys.readouterr().err


def test_only_the_commit_that_was_checked_is_pushed(checkout: Checkout, capsys) -> None:
    first = checkout.commit("more work")
    assert pushed(checkout) == 1  # never checked
    assert "run 'make prepush'" in capsys.readouterr().err
    assert checked(checkout, ("git", "status")) == 0
    second = checkout.commit("one more commit, after the checks")
    assert pushed(checkout) == 1  # another commit
    assert checkout.on_the_remote() not in (first, second)
    assert checked(checkout, ("git", "status")) == 0
    assert pushed(checkout) == 0
    assert checkout.on_the_remote() == second


def test_a_push_reads_the_pull_request_again(checkout: Checkout, capsys) -> None:
    head = checkout.commit("a correction")
    assert checked(checkout, ("git", "status")) == 0
    # between the checks and the push, the owner approves a pull request
    checkout.github = '[{"number": 7, "reviewDecision": "APPROVED", "statusCheckRollup": []}]'
    assert pushed(checkout, "7") == 1
    assert "is approved" in capsys.readouterr().err
    assert checkout.on_the_remote() != head
    # not approved and failing, with the owner's exception: the correcting push goes
    checkout.github = (
        '[{"number": 7, "reviewDecision": "", "statusCheckRollup": [{"conclusion": "FAILURE"}]}]'
    )
    assert pushed(checkout) == 1
    assert pushed(checkout, "7") == 0
    assert checkout.on_the_remote() == head
