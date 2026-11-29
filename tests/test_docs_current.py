"""The documents carry today's state on every push (decision A-8; owner, 2026-11-19).

The tutorial's opening line says when it was last verified and against which merged
pull request. The owner found it six days and twenty-four pull requests stale. It must
move with every push, together with the state document's status line, so the two are
checked against each other and against the repository's history here.
"""

from __future__ import annotations

import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

from tests.branches import DEVELOPMENT_BRANCH, foreign_branch, skip_on_a_foreign_branch

REPO = Path(__file__).resolve().parents[1]
TUTORIAL = (REPO / "docs" / "tutorial.md").read_text(encoding="utf-8")
STATE = (REPO / "docs" / "WHERE-WE-ARE.md").read_text(encoding="utf-8")


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=False)
    return done.stdout


def _tutorial() -> tuple[str, int]:
    match = re.search(
        r"^`Last verified: (\d{4}-\d{2}-\d{2})` .*?merge of PR (\d+)", TUTORIAL, re.MULTILINE
    )
    assert match, "the tutorial's opening has no `Last verified: <date>` ... PR <n> line"
    return match.group(1), int(match.group(2))


def _state() -> tuple[str, int]:
    match = re.search(
        r"^\*\*Status date:\*\* (\d{4}-\d{2}-\d{2}) .*?last merged PR: (\d+)",
        STATE,
        re.MULTILINE,
    )
    assert match, "WHERE-WE-ARE.md has no status line with a date and the last merged PR"
    return match.group(1), int(match.group(2))


def test_the_tutorial_and_the_state_document_agree() -> None:
    assert _tutorial() == _state()


Merge = tuple[int, str, str]  # the pull request's number, its merge commit, its branch


def merges_in(log: str) -> list[Merge]:
    """Every pull request merge in ``git log --format='%H %s'`` output, newest first.

    That is the order of the history, not of the numbers: a pull request opened earlier can
    be merged later (BACKLOG FB-218: PR 140 was merged after PR 141).
    """
    found = re.findall(
        r"^([0-9a-f]{40}) Merge pull request #(\d+) from [^/\s]+/(\S+)", log, re.MULTILINE
    )
    return [(int(number), commit, branch) for commit, number, branch in found]


def _merged() -> list[Merge]:
    return merges_in(_git("log", "-n", "200", "--format=%H %s"))


def allowed_numbers(merged: list[Merge], work_after_latest: int) -> set[int]:
    """The pull request numbers the documents may name, given the history.

    The documents are kept on the development branch, so they name its pull requests and
    no other branch's. Once any work follows the latest merge, which is the state of every
    push, they must name the newest one merged. A merge commit is the exception: the
    documents inside it were written before that merge, so they may also name the
    development branch's pull request before its newest (BACKLOG FB-172: PR 121 and 122).

    A pull request of another branch (the dependency bot's) changes no document and is
    never the number to name. The rule used to allow any of the last three merges on a
    merge commit; two or three merges of the bot in a row moved that window past the number
    the documents hold, and ``main`` stayed red until the next push and after it (FB-355).
    """
    ours = [number for number, _, branch in merged if branch == DEVELOPMENT_BRANCH]
    if not ours:  # a shallow checkout, or no merge of the development branch in view
        return set()
    newest = max(ours)
    if work_after_latest > 0:
        return {newest}
    return {newest} | {max((number for number in ours if number != newest), default=newest)}


def dated_by(merged: list[Merge], work_after_latest: int) -> str:
    """The commit whose date the status date is compared with.

    With work after the latest merge it is the commit under test. On a merge commit it is
    the tip the development branch had when it was last merged (the second parent of that
    merge): a merge of the dependency bot days later carries no document and must not make
    the status date look old (FB-355).
    """
    ours = [commit for _, commit, branch in merged if branch == DEVELOPMENT_BRANCH]
    return "HEAD" if work_after_latest > 0 or not ours else f"{ours[0]}^2"


def _work_after_the_latest_merge(merged: list[Merge]) -> int:
    if not merged:
        return 0
    return int(_git("rev-list", "--no-merges", "--count", f"{merged[0][1]}..HEAD").strip() or 0)


def test_the_last_merged_pull_request_is_the_one_in_history() -> None:
    """Both documents name the newest pull request of the development branch that is merged."""
    skip_on_a_foreign_branch("the state documents are")
    merged = _merged()
    after = _work_after_the_latest_merge(merged)
    allowed = allowed_numbers(merged, after)
    if not allowed:
        return
    if len(allowed) == 1 and not after:
        return  # a shallow checkout that ends at the merge: the one before it is not visible
    assert _state()[1] in allowed, (
        f"the documents say PR {_state()[1]}; the history allows {sorted(allowed)} "
        f"(pull requests of '{DEVELOPMENT_BRANCH}' only; newest merge of any branch "
        f"{merged[0][0]}, {after} commit(s) after it)"
    )


def test_which_branches_are_asked() -> None:
    assert foreign_branch({}) is None  # a local run, or a push to main
    assert foreign_branch({"GITHUB_HEAD_REF": ""}) is None
    assert foreign_branch({"GITHUB_HEAD_REF": DEVELOPMENT_BRANCH}) is None
    assert foreign_branch({"GITHUB_HEAD_REF": "dependabot/npm/next-15"}) == "dependabot/npm/next-15"
    # a push run names the branch in GITHUB_REF_NAME and leaves GITHUB_HEAD_REF empty
    assert foreign_branch({"GITHUB_REF_NAME": "main"}) is None
    assert foreign_branch({"GITHUB_REF_NAME": DEVELOPMENT_BRANCH}) is None
    assert foreign_branch({"GITHUB_REF_NAME": "dependabot/npm/next-15"}) == "dependabot/npm/next-15"
    # a pull request run: the merge ref is not a branch name, the head branch decides
    both = {"GITHUB_REF_NAME": "142/merge", "GITHUB_HEAD_REF": DEVELOPMENT_BRANCH}
    assert foreign_branch(both) is None


def _history(*merges: tuple[int, str]) -> list[Merge]:
    """``(number, "ours" or "bot")`` pairs, newest first, as ``_merged()`` gives them."""
    branch = {"ours": DEVELOPMENT_BRANCH, "bot": "dependabot/uv/python-minor-patch"}
    return [(number, f"{number:040x}", branch[whose]) for number, whose in merges]


def test_what_the_documents_may_name() -> None:
    two = _history((122, "ours"), (121, "ours"))
    assert allowed_numbers(two, work_after_latest=1) == {122}  # a push: must be current
    assert allowed_numbers(two, work_after_latest=0) == {122, 121}  # the merge commit (FB-172)
    assert allowed_numbers(two[:1], work_after_latest=0) == {122}
    assert allowed_numbers([], work_after_latest=3) == set()
    # only the bot's merges in view: there is nothing of ours to compare against
    assert allowed_numbers(_history((204, "bot")), work_after_latest=0) == set()


def test_the_bots_merges_never_move_the_number() -> None:
    # main on 2026-11-29 (FB-355): the documents inside said 207, and the older rule
    # allowed [203, 204, 208]
    main = _history((204, "bot"), (203, "bot"), (208, "ours"), (198, "bot"), (197, "bot"),
                    (207, "ours"), (206, "ours"))  # fmt: skip
    assert allowed_numbers(main, work_after_latest=0) == {208, 207}
    assert allowed_numbers(main, work_after_latest=1) == {208}  # the next push names 208
    # the merge of that push: its documents say 208, and the older rule allowed [203, 204, 209]
    after_the_next_merge = [*_history((209, "ours")), *main]
    assert allowed_numbers(after_the_next_merge, work_after_latest=0) == {209, 208}
    # a bot's pull request with a higher number than any of ours is still not the one to name
    higher = [*_history((211, "bot"), (210, "bot")), *after_the_next_merge]
    assert allowed_numbers(higher, work_after_latest=0) == {209, 208}
    assert allowed_numbers(higher, work_after_latest=2) == {209}
    # merged out of the order of the numbers, from another branch: 140 after 141 (FB-218)
    out_of_order = _history((140, "bot"), (141, "ours"), (139, "ours"))
    assert allowed_numbers(out_of_order, work_after_latest=0) == {141, 139}


def test_a_merge_is_read_with_its_branch() -> None:
    log = (
        f"{'a' * 40} Merge pull request #204 from reh3376/dependabot/docker_compose/dev-stack\n"
        f"{'b' * 40} fix: something (FB-001)\n"
        f"{'c' * 40} Merge pull request #208 from reh3376/{DEVELOPMENT_BRANCH}\n"
        f"{'d' * 40} Merge branch 'main' into {DEVELOPMENT_BRANCH}\n"
    )
    assert merges_in(log) == [
        (204, "a" * 40, "dependabot/docker_compose/dev-stack"),
        (208, "c" * 40, DEVELOPMENT_BRANCH),
    ]


def test_which_commit_dates_the_documents() -> None:
    main = _history((204, "bot"), (208, "ours"))
    assert dated_by(main, work_after_latest=0) == f"{208:040x}^2"  # not the bot's later merge
    assert dated_by(main, work_after_latest=1) == "HEAD"  # a push: the commit under test
    assert dated_by(_history((204, "bot")), work_after_latest=0) == "HEAD"
    assert dated_by([], work_after_latest=0) == "HEAD"


def test_the_status_date_is_not_older_than_the_newest_commit() -> None:
    skip_on_a_foreign_branch("the state documents are")
    merged = _merged()
    newest = _git(
        "log", "-n", "1", "--format=%cs", dated_by(merged, _work_after_the_latest_merge(merged))
    ).strip()
    if not newest:
        return
    # The documents are written before the commit that carries them, and CI may sit in
    # another time zone, so allow the day before the newest commit and nothing older.
    earliest = (date.fromisoformat(newest) - timedelta(days=1)).isoformat()
    assert _state()[0] >= earliest, (_state()[0], newest)


def _tutorial_prose() -> list[tuple[int, str, bool]]:
    """``(line number, text, in a diagram)`` of every line a reader reads as prose.

    Code blocks are left out; a Mermaid diagram is kept, because its labels are read.
    Link targets, slide ids and inline code are not prose and are removed from a line.
    """
    lines: list[tuple[int, str, bool]] = []
    fence = ""
    for number, line in enumerate(TUTORIAL.split("\n"), start=1):
        if line.startswith("```"):
            fence = "" if fence else (line[3:].strip() or "code")
            continue
        if fence and fence != "mermaid":
            continue
        text = re.sub(r"<!--.*?-->|\]\([^)]*\)|`[^`]*`", " ", line)
        lines.append((number, text, bool(fence)))
    return lines


def test_the_tutorial_is_written_in_the_third_person() -> None:
    """The owner, 2026-11-23: "I want the entire tutorial written in third person narration."

    No line addresses the reader or speaks as the writers. In a diagram a single capital
    letter is a node's id, so only the lower-case words are looked for there.
    """
    prose = re.compile(
        r"(?<![\w'-])(you|your|yours|yourself|we|us|our|ours|I|my|mine)(?![\w'-])", re.I
    )
    diagram = re.compile(r"(?<![\w'-])(you|your|yours|yourself|we|us|our|ours|my|mine)(?![\w'-])")
    found = [
        f"line {number}: {match.group(0)!r} in {text.strip()[:70]!r}"
        for number, text, in_diagram in _tutorial_prose()
        if (match := (diagram if in_diagram else prose).search(text))
    ]
    assert not found, "docs/tutorial.md is third-person narration:\n" + "\n".join(found[:20])


def test_the_third_person_check_can_fail() -> None:
    prose = re.compile(r"(?<![\w'-])(you|your|we|our|I)(?![\w'-])", re.I)
    assert prose.search("When you add a route") and prose.search("Where We Are Today")
    assert not prose.search("a site's own people build what the site needs")
    assert not prose.search("[U3](#u3--the-hub-you-run)".replace("](#u3--the-hub-you-run)", " "))
