"""Which branches are asked to keep the working documents current.

The state documents and the backlog are maintained on ``main`` and on the development
branch. A branch made by someone else (the dependency bot) carries the documents of the
``main`` it was cut from or last merged, and nobody maintains them there, so the checks that
compare the documents with the history are not asked of it (BACKLOG FB-214, FB-353).
"""

from __future__ import annotations

import os

import pytest

# The branch the working documents are kept on (CLAUDE.md, "How work is done here").
DEVELOPMENT_BRANCH = "reh3376_dev01"
CHECKED_BRANCHES = {"main", DEVELOPMENT_BRANCH}


def foreign_branch(environment: dict[str, str]) -> str | None:
    """The branch under test in CI, when it is neither ``main`` nor the development branch.

    GitHub names the branch in ``GITHUB_HEAD_REF`` on a pull request run and in
    ``GITHUB_REF_NAME`` on a push run; outside CI neither is set and every check runs.
    FB-214: PR 140 failed on exactly this once the job had the full history. FB-353: every
    pull request of the dependency bot failed on it until its branch was updated by hand.
    """
    head = environment.get("GITHUB_HEAD_REF", "").strip()
    branch = head or environment.get("GITHUB_REF_NAME", "").strip()
    return branch if branch and branch not in CHECKED_BRANCHES else None


def skip_on_a_foreign_branch(what: str) -> None:
    """Skip the running test, with its reason, on a branch where ``what`` is not maintained.

    ``what`` completes the sentence "... not maintained on that branch": "the backlog is".
    """
    other = foreign_branch(dict(os.environ))
    if other is not None:
        pytest.skip(
            f"branch '{other}' is neither main nor '{DEVELOPMENT_BRANCH}': {what} not "
            "maintained on that branch; the check runs on main after the merge"
        )
