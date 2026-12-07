"""Tag persistence — JSON definition files and optional value persistence.

Tag definitions are stored as JSON files (Git-native).  This means tag
configurations can be:
    - Version-controlled alongside the codebase
    - Reviewed in PRs (unlike Ignition's opaque XML exports)
    - Diff'd for change history
    - Deployed via CI/CD

Runtime values are ephemeral (in-memory) by default.  Memory tags with
`persist=True` can optionally save their values to a JSON sidecar file
that is loaded on startup.

File layout:
    tags/
        distillery01/
            utility01.tags.json      # tag definitions for this area
            fermentation01.tags.json
        granary/
            ...
    tags/.values.json                # persisted Memory tag values (optional)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter, ValidationError

from forge_ot.tag_engine.models import (
    BaseTag,
    MemoryTag,
    TagUnion,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from forge_ot.tag_engine.registry import TagRegistry

logger = logging.getLogger(__name__)

_tag_adapter = TypeAdapter(TagUnion)


@dataclass(frozen=True)
class TagRefusal:
    """A tag definition that was not loaded, and why (FB-375).

    A refused definition is never only a log line: the host shows each one on the module's
    status and the adapter counts it on its health.
    """

    file: str
    path: str | None  # the tag's path, when the definition got as far as naming one
    cause: str

    def describe(self) -> dict[str, str | None]:
        return {"file": self.file, "path": self.path, "cause": self.cause}

    def __str__(self) -> str:
        name = f"tag {self.path!r}" if self.path else "a tag definition"
        return f"{name} in {self.file} is refused: {self.cause}"


@dataclass
class TagLoad:
    """What a load of tag definitions did: how many were loaded, and each one refused."""

    loaded: int = 0
    refused: list[TagRefusal] = field(default_factory=list)


def place_refusal(tag: BaseTag, areas: Mapping[str, str]) -> str | None:
    """Why the place a tag declares cannot be taken, or None when it can (FB-375).

    Every value belongs to a machine in an area, and a tag says which: nothing is read from
    the shape of its path. ``areas`` is the area each machine was put in by the tags loaded
    before this one; a machine stands in one area.
    """
    for name, value in (("machine (equipment_id)", tag.equipment_id), ("area", tag.area)):
        if not value.strip():
            return f"it declares no {name}"
        if value != value.strip():
            return f"its {name} {value!r} begins or ends with a space"
    known = areas.get(tag.equipment_id)
    if known is not None and known != tag.area:
        return (
            f"it puts machine {tag.equipment_id!r} in area {tag.area!r}, and an earlier tag "
            f"put it in area {known!r}"
        )
    return None


def _why_invalid(error: ValidationError) -> str:
    """A validation error in a line: where and what, without the values it was given."""
    problems = [
        f"{'.'.join(str(part) for part in problem['loc']) or 'the definition'}: {problem['msg']}"
        for problem in error.errors(include_url=False, include_input=False)[:3]
    ]
    more = len(error.errors()) - len(problems)
    return "; ".join(problems) + (f"; and {more} more" if more > 0 else "")


async def load_tags_from_directory(
    registry: TagRegistry,
    directory: Path,
    *,
    recursive: bool = True,
) -> TagLoad:
    """Load the tag definitions of a site: every ``.tags.json`` file under a directory.

    Each file holds a list of definitions. A definition is loaded, or it is refused with its
    cause and the others go on: one that is not valid, one that declares no machine or no
    area, one that puts a machine in a second area, one whose path another tag has. A file
    that cannot be read as a list is refused whole. Nothing is skipped in silence.
    """
    load = TagLoad()

    def refuse(file: Path, path: str | None, cause: str) -> None:
        refusal = TagRefusal(file=file.name, path=path, cause=cause)
        load.refused.append(refusal)
        logger.warning("%s", refusal)

    if not directory.exists():
        refuse(directory, None, "the tag directory does not exist")
        return load

    areas: dict[str, str] = {}
    for known in registry.paths:
        held = await registry.get_definition(known)
        if held is not None and held.equipment_id:
            areas.setdefault(held.equipment_id, held.area)

    pattern = "**/*.tags.json" if recursive else "*.tags.json"
    for tag_file in sorted(directory.glob(pattern)):
        try:
            data = json.loads(tag_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            refuse(tag_file, None, f"the file cannot be read as JSON: {error}")
            continue
        if not isinstance(data, list):
            refuse(tag_file, None, f"the file holds a {type(data).__name__}, not a list of tags")
            continue

        loaded = 0
        for item in data:
            path = item.get("path") if isinstance(item, dict) else None
            path = path if isinstance(path, str) else None
            try:
                tag = _tag_adapter.validate_python(item)
            except ValidationError as error:
                refuse(tag_file, path, _why_invalid(error))
                continue
            cause = place_refusal(tag, areas)
            if cause is not None:
                refuse(tag_file, tag.path, cause)
                continue
            try:
                await registry.register(tag)
            except ValueError:
                refuse(tag_file, tag.path, "another tag has this path")
                continue
            areas[tag.equipment_id] = tag.area
            loaded += 1
        load.loaded += loaded
        logger.info("Loaded %d tags from %s", loaded, tag_file.name)

    return load


async def save_tags_to_file(
    registry: TagRegistry,
    file_path: Path,
) -> int:
    """Save all tag definitions to a single JSON file.

    Returns the number of tags saved.
    """
    definitions = await registry.to_definitions_list()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(
        json.dumps(definitions, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    logger.info("Saved %d tag definitions to %s", len(definitions), file_path)
    return len(definitions)


async def load_persisted_values(
    registry: TagRegistry,
    values_file: Path,
) -> int:
    """Load persisted Memory tag values from a JSON sidecar file.

    Only restores values for Memory tags that have persist=True.
    Returns the count of values restored.
    """
    if not values_file.exists():
        return 0

    try:
        data = json.loads(values_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Failed to read persisted values: %s", e)
        return 0

    if not isinstance(data, dict):
        return 0

    restored = 0
    for path, saved_value in data.items():
        tag = await registry.get_definition(path)
        if tag is None:
            continue
        if not isinstance(tag, MemoryTag) or not tag.persist:
            continue

        await registry.update_value(path, saved_value)
        restored += 1

    logger.info("Restored %d persisted Memory tag values", restored)
    return restored


async def save_persisted_values(
    registry: TagRegistry,
    values_file: Path,
) -> int:
    """Save Memory tag values (persist=True only) to a JSON sidecar file.

    Returns the count of values saved.
    """
    from forge_ot.tag_engine.models import MemoryTag

    values: dict[str, Any] = {}
    tags = await registry.find_by_type(MemoryTag.model_fields["tag_type"].default)
    # The above returns BaseTag objects — we need to filter for MemoryTag
    # and check persist flag
    for tag in tags:
        if isinstance(tag, MemoryTag) and tag.persist:
            tv = await registry.get_value(tag.path)
            if tv is not None and tv.value is not None:
                values[tag.path] = tv.value

    values_file.parent.mkdir(parents=True, exist_ok=True)
    values_file.write_text(
        json.dumps(values, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    logger.info("Saved %d persisted Memory tag values", len(values))
    return len(values)
