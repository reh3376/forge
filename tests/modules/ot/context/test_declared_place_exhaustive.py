"""Where a record says it belongs, checked over every case in a bound (FB-375).

  M-1  a record's machine, area and site are what its tag and its module declare, and
       nothing of them is read from the tag's path; a tag that declares no machine or no
       area, or that puts a machine in a second area, is never loaded.

The bound: every combination of a machine as a tag may spell it (left out, empty, blank,
padded, two real names), an area likewise, seven shapes of path (among them paths whose
segments name another machine, another area and another site), and what an earlier tag
said of the same machine (nothing, the same area, another area). Each is written as a
site's tag file, loaded by the real loader into the real registry, and each tag that is
loaded goes through the real enrichment and the real record builder for two sites.

The skill ``.claude/skills/verify-ot-declared-place`` says how to run it and how to read a
failure.
"""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from forge_ot.context.record_builder import build_ot_record
from forge_ot.context.resolvers import EnrichmentContext, EnrichmentPipeline
from forge_ot.opcua_client.types import QualityCode
from forge_ot.tag_engine.models import TagValue
from forge_ot.tag_engine.persistence import load_tags_from_directory
from forge_ot.tag_engine.registry import TagRegistry

if TYPE_CHECKING:
    from pathlib import Path

LEFT_OUT = object()
MACHINES = (LEFT_OUT, "", "  ", " Filler01", "Filler01", "Crane07")
AREAS = (LEFT_OUT, "", " ", "Packaging ", "Packaging", "Warehouse")
PATHS = (
    "Signal",
    "Filler01/Signal",
    "SMP/sample01/Packaging/Filler01/Signal",
    "SMP/sample01/Packaging/Filler01/Status/Signal",
    "Other/Elsewhere/Warehouse/Crane07/Signal",
    "Crane07/Warehouse/Other/Elsewhere/Deep/Down/Signal",
    "a/b/c/d/e/f/g/h",
)
#: the area an earlier tag of the same file put the tag's machine in, or None for no such tag
EARLIER = (None, "Packaging", "Warehouse")
SITES = ("sample01", "Other")
NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


def clean(value: object) -> bool:
    return isinstance(value, str) and value != "" and value == value.strip()


def cases() -> list[tuple[object, object, str, str | None]]:
    return list(itertools.product(MACHINES, AREAS, PATHS, EARLIER))


def definition(machine: object, area: object, path: str) -> dict[str, Any]:
    out: dict[str, Any] = {"tag_type": "memory", "path": path}
    if machine is not LEFT_OUT:
        out["equipment_id"] = machine
    if area is not LEFT_OUT:
        out["area"] = area
    return out


def place_of(tag: Any, site: str, pipeline: type[EnrichmentPipeline]) -> tuple[Any, Any, Any]:
    """The machine, area and site of a record built for a tag, by the real builder."""
    record = build_ot_record(
        tag=tag,
        tag_value=TagValue(value=1.0, quality=QualityCode.GOOD, timestamp=NOW),
        enrichment=pipeline(site=site).enrich(tag),
        source_timestamp_origin="forge",
    )
    return record.context.equipment_id, record.context.area, record.context.site


async def check(directory: Path, pipeline: type[EnrichmentPipeline] = EnrichmentPipeline) -> int:
    """Every case of the bound; returns how many tags were loaded."""
    loaded = 0
    for n, (machine, area, path, earlier) in enumerate(cases()):
        folder = directory / str(n)
        folder.mkdir()
        tags = [definition(machine, area, path)]
        if earlier is not None and clean(machine):
            tags.insert(0, definition(machine, earlier, "the/tag/before/it"))
        (folder / "site.tags.json").write_text(json.dumps(tags), encoding="utf-8")
        registry = TagRegistry()
        result = await load_tags_from_directory(registry, folder)

        expected = clean(machine) and clean(area)
        if expected and len(tags) == 2:
            expected = earlier == area
        what = (machine, area, path, earlier)
        assert result.loaded + len(result.refused) == len(tags), what
        assert (path in registry.paths) is expected, what
        if not expected:
            (refusal,) = [r for r in result.refused if r.path == path]
            assert refusal.cause and refusal.file == "site.tags.json", what
            continue
        loaded += 1
        tag = await registry.get_definition(path)
        for site in SITES:
            assert place_of(tag, site, pipeline) == (machine, area, site), what
    return loaded


async def test_a_records_place_is_what_is_declared_and_never_read_from_the_path(
    tmp_path: Path,
) -> None:
    loaded = await check(tmp_path)
    # two clean machines, two clean areas, seven paths; with an earlier tag only when it
    # put the machine in the same area
    assert loaded == 2 * 2 * 7 * 2
    assert len(cases()) == 6 * 6 * 7 * 3


class ReadsThePath(EnrichmentPipeline):
    """The pipeline as it was: the place taken from the position of a segment in the path."""

    def enrich(self, tag: Any) -> EnrichmentContext:
        parts = tag.path.split("/")
        return EnrichmentContext(
            site=parts[0],
            area=parts[2] if len(parts) >= 3 else None,
            equipment_id=parts[-2] if len(parts) >= 2 else None,
        )


async def test_the_check_catches_a_pipeline_that_reads_the_path(tmp_path: Path) -> None:
    with pytest.raises(AssertionError):
        await check(tmp_path, ReadsThePath)
