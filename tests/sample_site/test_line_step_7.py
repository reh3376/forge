"""The line, step 7: each record names where it belongs, and the hub knows the shifts (FB-375).

On the real wire: the simulated machine, forge-ot hosted by the hub with its link, the
hub's store, and the site's own files. Then every fault stage 7 must catch, each made on the
real parts where it can be.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import line_check
import pytest

from forge_ot.context.resolvers import EnrichmentContext, EnrichmentPipeline
from tests.sample_site.conftest import SITE, Running, over

if TYPE_CHECKING:
    from pathlib import Path

EXECUTE = 20  # seconds into the machine's day: it makes parts for three more minutes
CALENDAR = line_check.newest_calendar()
TAGS = line_check.sample_tags()


def test_each_record_names_where_it_belongs_and_the_hub_knows_the_shift(hosted, site_at) -> None:
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        get = over(hub)
        said = line_check.stage_7(get, site=site, wait=30)
        assert said.startswith("stage 7 holds: "), said
        assert "of 6 signals each name the machine and area their tag declares" in said
        assert "the site 'sample01'" in said and "version 1 of the site's shift calendar" in said

        # the same, read here: what a record carries, and what the hub says of itself
        count = next(path for path, signal in TAGS.items() if signal == "total")
        context = get("/v1/records/latest", {"tag_path": count})["record"]["context"]
        assert (context["equipment_id"], context["area"], context["site"]) == (
            "Filler01",
            "Packaging",
            "sample01",
        )
        assert context["shift_id"] is None  # a shift is asked for, never stored
        stats = get("/v1/ingest/stats", {})["pipeline"]["stats"]
        assert stats["missing_context"] == 0 and stats["received"] >= 6
        info = get("/v1/info", {})
        assert info["ot_module"]["tags_loaded"] == 6
        assert info["ot_module"]["tags_refused"] == {"count": 0, "first": []}
        assert info["shift_calendar"]["sites"]["sample01"]["newest_version"] == 1
        health = get("/v1/health", {})["components"]["shift-calendar"]
        assert health["status"] == "ok"

        # the owner's example, on the running hub: a time one second from a shift's edge
        edge = {"at": "2026-12-07T11:59:59.600Z", "margin_seconds": 1.0}
        answer = get("/v1/context/shifts/resolve", {}, edge)
        assert answer["certain"] is False
        assert [c["name"] for c in answer["candidates"]] == ["night", "day"]


def test_stage_7_catches_a_module_that_reads_the_place_from_the_tag_path(
    hosted, site_at, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fault step 7 was written for: the machine, the area and the site taken from the
    position of a segment in the tag's path. For the sample machine the first two happen to
    come out right, and the site comes out as the enterprise."""

    def by_position(self: EnrichmentPipeline, tag: Any) -> EnrichmentContext:
        parts = tag.path.split("/")
        return EnrichmentContext(site=parts[0], area=parts[2], equipment_id=parts[-2])

    monkeypatch.setattr(EnrichmentPipeline, "enrich", by_position)
    site = site_at(EXECUTE)
    with (
        Running(site=site) as machine,
        hosted(machine.endpoint, site=site, link=True) as hub,
        pytest.raises(line_check.LineBroken, match="its tag and its module declare") as broken,
    ):
        line_check.stage_7(over(hub), site=site, wait=8)
    assert "('Filler01', 'Packaging', 'SMP')" in str(broken.value)


def test_stage_7_catches_a_tag_that_declares_no_machine(hosted, site_at) -> None:
    """Such a tag is refused when the site's tags are loaded: forge-ot does not read it,
    and says so on its status and its health with the cause."""
    site = site_at(EXECUTE)
    tags_file = site / "ot" / "tags" / "filler01.tags.json"
    tags = json.loads(tags_file.read_text(encoding="utf-8"))
    refused = tags[0]["path"]
    del tags[0]["equipment_id"]
    tags_file.write_text(json.dumps(tags), encoding="utf-8")
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        with pytest.raises(line_check.LineBroken, match=r"refused 1 tag definition\(s\)") as broken:
            line_check.stage_7(over(hub), site=site, wait=8)
        assert f"{refused}: it declares no machine (equipment_id)" in str(broken.value)
        module = over(hub)("/v1/info", {})["ot_module"]
        assert module["tags_loaded"] == 5 and module["adapter_state"] == "DEGRADED"
        assert module["tags_refused"]["first"] == [
            {
                "file": "filler01.tags.json",
                "path": refused,
                "cause": "it declares no machine (equipment_id)",
            }
        ]


def _hub_site(site: Path, tmp_path: Path) -> Path:
    """A second copy of a site: the one the hub is started from, to differ from the check's."""
    copy = tmp_path / "the-hubs-site"
    shutil.copytree(site, copy)
    return copy


def test_stage_7_catches_a_hub_that_holds_no_calendar(hosted, site_at, tmp_path) -> None:
    site = site_at(EXECUTE)
    without = _hub_site(site, tmp_path)
    for document in (without / "calendar").glob("*.json"):
        document.unlink()
    with (
        Running(site=site) as machine,
        hosted(machine.endpoint, site=without, link=True) as hub,
        pytest.raises(line_check.LineBroken, match="holds no shift calendar of site sample01"),
    ):
        line_check.stage_7(over(hub), site=site, wait=8)


def test_stage_7_catches_a_hub_that_answers_by_an_older_calendar(hosted, site_at, tmp_path) -> None:
    """The site has a second version; the hub was started before it existed."""
    site = site_at(EXECUTE)
    older = _hub_site(site, tmp_path)
    second = {**CALENDAR, "version": 2, "exceptions": [{"date": "2026-12-25", "shifts": []}]}
    (site / "calendar" / "shifts.v2.json").write_text(json.dumps(second), encoding="utf-8")
    with (
        Running(site=site) as machine,
        hosted(machine.endpoint, site=older, link=True) as hub,
        pytest.raises(line_check.LineBroken, match="the hub answers by version 1 of site"),
    ):
        line_check.stage_7(over(hub), site=site, wait=8)


# -- what the hub says of a shift, held to its own times -----------------------------------

AT = datetime(2026, 12, 7, 16, 0, 0, tzinfo=UTC)  # 10:00 by the site's clock
DAY = {
    "name": "day",
    "date": "2026-12-07",
    "start": "2026-12-07T12:00:00Z",
    "end": "2026-12-07T20:00:00Z",
}
LATE = {
    "name": "late",
    "date": "2026-12-07",
    "start": "2026-12-07T20:00:00Z",
    "end": "2026-12-08T04:00:00Z",
}


def answering(**said: Any):
    answer = {
        "site": "sample01",
        "calendar_version": 1,
        "certain": True,
        "shift": DAY,
        "candidates": [],
        "none_planned": False,
        **said,
    }
    return lambda path, query, body=None: answer


def test_an_answer_the_calendar_and_its_own_times_bear_out_is_taken() -> None:
    assert line_check.shift_differences(answering(), CALENDAR, AT, 1.0, "x") == []
    edge = AT + timedelta(hours=4)
    two = answering(certain=False, shift=None, candidates=[DAY, LATE])
    assert line_check.shift_differences(two, CALENDAR, edge, 1.0, "x") == []


@pytest.mark.parametrize(
    ("said", "margin", "found"),
    [
        ({"calendar_version": 2}, 1.0, "the hub answers by version 2 of site sample01"),
        ({"site": "elsewhere"}, 1.0, "the hub answers by version 1 of site elsewhere"),
        ({"shift": {**DAY, "name": "swing"}}, 1.0, "shift 'swing' is not in the calendar"),
        ({"shift": {**DAY, "date": "2026-12-06"}}, 1.0, "starts on another date"),
        ({"shift": {**DAY, "end": DAY["start"]}}, 1.0, "ends before it starts"),
        ({"shift": LATE}, 1.0, "shift 'late' of 2026-12-07 does not run then"),
        ({"shift": DAY}, 5 * 3600.0, "is certain of shift 'day', and the margin leaves it"),
        (
            {"certain": False, "shift": None, "candidates": [DAY, LATE]},
            0.0,
            "not certain of the shift of an instant with no margin",
        ),
        (
            {"certain": False, "shift": None, "candidates": [DAY]},
            1.0,
            "names fewer than two possibilities",
        ),
        (
            {"certain": False, "shift": None, "candidates": [DAY, LATE]},
            1.0,
            "shift 'late' of 2026-12-07 does not run then",
        ),
    ],
)
def test_stage_7_catches_an_answer_that_does_not_hold(
    said: dict[str, Any], margin: float, found: str
) -> None:
    problems = line_check.shift_differences(answering(**said), CALENDAR, AT, margin, "x")
    assert any(found in problem for problem in problems), problems


def test_the_calendar_read_the_plain_way() -> None:
    """Stage 7's own reading of the calendar, for an instant far from a change of the
    clocks: the wall clock, and a shift that runs past midnight belongs to the day before."""
    for at, expected in (
        ("2026-01-15T18:00:00+00:00", ("day", "2026-01-15")),  # 12:00 by the site's clock
        ("2026-01-15T21:00:00+00:00", ("late", "2026-01-15")),  # 15:00
        ("2026-01-16T05:00:00+00:00", ("night", "2026-01-15")),  # 23:00
        ("2026-01-16T09:00:00+00:00", ("night", "2026-01-15")),  # 03:00 the next morning
        ("2026-01-16T12:00:00+00:00", ("day", "2026-01-16")),  # 06:00: the day shift begins
    ):
        assert line_check.plain_shift(CALENDAR, datetime.fromisoformat(at)) == expected
    weekdays = {
        **CALENDAR,
        "patterns": [
            {
                "from": "2020-01-01",
                "shifts": [{"name": "day", "start": "06:00", "end": "14:00", "days": ["mon"]}],
            }
        ],
    }
    thursday = datetime(2026, 1, 15, 18, 0, 0, tzinfo=UTC)
    assert line_check.plain_shift(weekdays, thursday) is None
    assert line_check.newest_calendar(SITE)["version"] == 1
