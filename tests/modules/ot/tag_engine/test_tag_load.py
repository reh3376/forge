"""A site's tag definitions are loaded, or refused with their cause (FB-375).

Every value belongs to a machine in an area, and a tag says which: nothing is read from the
shape of its path. A definition that says none, or that cannot be read, is never skipped in
silence: it is on the load's result, on the module's status and on the adapter's health.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from forge_core.clock_judgement import Condition
from forge_core.models.adapter import AdapterState
from forge_ot.adapter import TAG_REFUSED, OTModuleAdapter
from forge_ot.tag_engine.models import MemoryTag
from forge_ot.tag_engine.persistence import (
    TagLoad,
    TagRefusal,
    load_tags_from_directory,
    place_refusal,
)
from forge_ot.tag_engine.registry import TagRegistry

if TYPE_CHECKING:
    from pathlib import Path

PATH = "SMP/sample01/Packaging/Filler01/StateCurrent"


def tag(path: str = PATH, **more: Any) -> dict[str, Any]:
    definition = {
        "tag_type": "memory",
        "path": path,
        "equipment_id": "Filler01",
        "area": "Packaging",
    }
    definition.update(more)
    return {key: value for key, value in definition.items() if value is not ...}


async def load(directory: Path, **files: Any) -> tuple[TagLoad, TagRegistry]:
    for name, content in files.items():
        text = content if isinstance(content, str) else json.dumps(content)
        (directory / f"{name}.tags.json").write_text(text, encoding="utf-8")
    registry = TagRegistry()
    return await load_tags_from_directory(registry, directory), registry


async def test_a_tag_that_declares_its_machine_and_its_area_is_loaded(tmp_path: Path) -> None:
    result, registry = await load(tmp_path, a=[tag(), tag(PATH + "2")])
    assert (result.loaded, result.refused) == (2, [])
    held = await registry.get_definition(PATH)
    assert held is not None and (held.equipment_id, held.area) == ("Filler01", "Packaging")


@pytest.mark.parametrize(
    ("changes", "cause"),
    [
        ({"equipment_id": ...}, "it declares no machine (equipment_id)"),
        ({"equipment_id": ""}, "it declares no machine (equipment_id)"),
        ({"equipment_id": "   "}, "it declares no machine (equipment_id)"),
        ({"equipment_id": " Filler01"}, "its machine (equipment_id) ' Filler01' begins or ends"),
        ({"area": ...}, "it declares no area"),
        ({"area": ""}, "it declares no area"),
        ({"area": "Packaging "}, "its area 'Packaging ' begins or ends with a space"),
    ],
)
async def test_a_tag_that_does_not_say_where_it_belongs_is_refused(
    tmp_path: Path, changes: dict[str, Any], cause: str
) -> None:
    result, registry = await load(tmp_path, a=[tag(**changes), tag(PATH + "2")])
    assert result.loaded == 1 and registry.paths == [PATH + "2"]
    (refusal,) = result.refused
    assert (refusal.file, refusal.path) == ("a.tags.json", PATH)
    assert cause in refusal.cause and cause in str(refusal)


async def test_a_machine_stands_in_one_area(tmp_path: Path) -> None:
    """The second tag that puts a machine elsewhere is refused; the first stands. It holds
    across files, and against tags the registry held before the load."""
    result, registry = await load(
        tmp_path,
        a=[tag(), tag(PATH + "2", area="Warehouse"), tag(PATH + "3")],
        b=[
            tag(PATH + "4", area="Warehouse"),
            tag(PATH + "5", equipment_id="Crane07", area="Warehouse"),
        ],
    )
    assert result.loaded == 3
    assert [(r.file, r.path) for r in result.refused] == [
        ("a.tags.json", PATH + "2"),
        ("b.tags.json", PATH + "4"),
    ]
    assert all(
        "it puts machine 'Filler01' in area 'Warehouse', and an earlier tag put it in area "
        "'Packaging'" in r.cause
        for r in result.refused
    )
    more = tmp_path / "more"
    more.mkdir()
    (more / "c.tags.json").write_text(
        json.dumps([tag(PATH + "6", equipment_id="Crane07", area="Packaging")]), encoding="utf-8"
    )
    again = await load_tags_from_directory(registry, more)
    assert (
        again.loaded == 0 and "an earlier tag put it in area 'Warehouse'" in again.refused[0].cause
    )


async def test_what_cannot_be_read_is_refused_and_the_rest_goes_on(tmp_path: Path) -> None:
    result, registry = await load(
        tmp_path,
        a=[tag(), tag(), tag(PATH + "2", data_type="Imaginary"), 5, {"tag_type": "memory"}],
        b="{",
        c={"path": PATH},
        d=[tag(PATH + "9")],
    )
    assert result.loaded == 2 and registry.paths == [PATH, PATH + "9"]
    causes = [(r.file, r.path, r.cause) for r in result.refused]
    assert causes[0] == ("a.tags.json", PATH, "another tag has this path")
    assert causes[1][:2] == ("a.tags.json", PATH + "2") and "data_type" in causes[1][2]
    assert "Imaginary" not in causes[1][2]  # where and what, not the value it was given
    assert causes[2][:2] == ("a.tags.json", None)
    assert causes[3][:2] == ("a.tags.json", None) and "path" in causes[3][2]
    assert (
        causes[4] == ("b.tags.json", None, causes[4][2])
        and "cannot be read as JSON" in causes[4][2]
    )
    assert causes[5] == ("c.tags.json", None, "the file holds a dict, not a list of tags")
    assert len(causes) == 6


async def test_a_tag_directory_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    result = await load_tags_from_directory(TagRegistry(), tmp_path / "absent")
    assert result.loaded == 0
    assert [(r.file, r.cause) for r in result.refused] == [
        ("absent", "the tag directory does not exist")
    ]


def test_the_rule_for_a_tags_place() -> None:
    held = MemoryTag(path=PATH, equipment_id="Filler01", area="Packaging")
    assert place_refusal(held, {}) is None
    assert place_refusal(held, {"Filler01": "Packaging", "Crane07": "Warehouse"}) is None
    assert "an earlier tag put it in area 'Warehouse'" in (
        place_refusal(held, {"Filler01": "Warehouse"}) or ""
    )
    assert place_refusal(MemoryTag(path=PATH), {}) == "it declares no machine (equipment_id)"


# -- on the adapter's health ---------------------------------------------------------------

REFUSED = [
    TagRefusal(file="a.tags.json", path=PATH, cause="it declares no machine (equipment_id)"),
    TagRefusal(file="a.tags.json", path=None, cause="the file holds a dict, not a list of tags"),
]


async def test_refused_definitions_are_on_the_adapters_health_from_its_start() -> None:
    adapter = OTModuleAdapter(registry=TagRegistry())
    adapter.tags_refused(REFUSED)
    await adapter.start()
    health = await adapter.health()
    assert health.state == AdapterState.DEGRADED
    assert health.refusals == {TAG_REFUSED: 2}
    assert health.records_failed == 0  # definitions, not values
    for said in (health.last_refusal, health.error_message):
        assert said is not None and said.startswith("2 tag definitions were refused at load; ")
        assert "a tag definition in a.tags.json is refused: the file holds a dict" in said
    await adapter.stop()


async def test_a_module_with_every_tag_loaded_is_healthy() -> None:
    adapter = OTModuleAdapter(registry=TagRegistry())
    adapter.tags_refused([])
    await adapter.start()
    health = await adapter.health()
    assert health.state == AdapterState.HEALTHY and health.refusals == {}
    assert health.last_refusal is None
    await adapter.stop()


async def test_a_clock_that_recovers_does_not_hide_the_refused_definitions() -> None:
    """A connection's clock becomes unreadable and readable again: the adapter was degraded
    for its tags before, and still is after, with the tags named again."""
    adapter = OTModuleAdapter(registry=TagRegistry())
    adapter.tags_refused(REFUSED[:1])
    await adapter.start()
    await adapter._on_clock_state("PLC1", Condition.STEADY, Condition.UNREADABLE, "no answer")
    during = await adapter.health()
    assert during.last_refusal is not None and "connection 'PLC1'" in during.last_refusal
    await adapter._on_clock_state("PLC1", Condition.UNREADABLE, Condition.STEADY, None)
    after = await adapter.health()
    assert after.state == AdapterState.DEGRADED
    assert after.last_refusal is not None
    assert after.last_refusal.startswith("1 tag definition was refused at load; ")
    assert after.refusals[TAG_REFUSED] == 1
    await adapter.stop()
