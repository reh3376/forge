"""One reader: no door converts a record, a manifest or a health but through it (FB-428 part 1;
the design record's §3.5).

A record, a manifest or a health enters Forge by one of two forms: the proto message from the
wire, or its dict form in process. ``forge_core.link.reader`` is the one door through which
either is read (``read_record``, ``read_manifest``, ``read_health``): what it holds a value to,
every door holds it to, and in FB-428's second part it is given the agreed release. A door that
called a converter itself would skip that. This test reads the Python source of forge-core, the
hub and every module with ``ast`` and fails, naming the file and the line, on:

* a call of a converter of either form (``proto_to_contextual_record``, ``proto_to_record_value``,
  ``proto_to_manifest``, ``proto_to_health`` and their dict forms ``_proto_to_*``);
* a call of ``proto_to_pydantic`` for a ``ContextualRecord``, a ``RecordValue``, an
  ``AdapterManifest`` or an ``AdapterHealth``, or for a type it cannot tell;
* an import of a converter under another name,

outside the reader and the two converter files. It is shown to catch a planted call in a copy
made in a scratch folder, never in the tree.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from tests.samples import REPO_ROOT

if TYPE_CHECKING:
    from pathlib import Path

LINK = "forge-core/src/python/forge_core/link"
#: The reader and the two converters it reads through: the only places a converter is called.
READER_FILES = (f"{LINK}/reader.py", f"{LINK}/proto_bridge.py", f"{LINK}/serialization.py")
#: The converters of a record, a manifest and a health, of the proto form and the dict form.
CONVERTERS = frozenset(
    {
        "proto_to_contextual_record",
        "proto_to_record_value",
        "proto_to_manifest",
        "proto_to_health",
        "_proto_to_contextual_record",
        "_proto_to_record_value",
        "_proto_to_manifest",
        "_proto_to_health",
    }
)
#: What ``proto_to_pydantic`` reads only through the reader.
READ_BY_THE_READER = frozenset(
    {"ContextualRecord", "RecordValue", "AdapterManifest", "AdapterHealth"}
)


def sources(root: Path) -> list[Path]:
    """The Python source of forge-core, the hub and every module, under ``root``."""
    folders = [
        root / "forge-core/src",
        root / "forge-hub/src",
        *sorted(root.glob("forge-modules/*/src")),
    ]
    return sorted(
        path
        for folder in folders
        for path in folder.rglob("*.py")
        if "proto_gen" not in path.parts and "__pycache__" not in path.parts
    )


def _called(call: ast.Call) -> str:
    target = call.func
    if isinstance(target, ast.Attribute):
        return target.attr
    return target.id if isinstance(target, ast.Name) else ""


def _converts(call: ast.Call) -> str | None:
    """Why this call converts a record, a manifest or a health, or None when it does not."""
    name = _called(call)
    if name in CONVERTERS:
        return f"calls {name}"
    if name != "proto_to_pydantic":
        return None
    named = call.args[1] if len(call.args) > 1 else None
    for keyword in call.keywords:
        if keyword.arg == "target_type":
            named = keyword.value
    if not (isinstance(named, ast.Constant) and isinstance(named.value, str)):
        return "calls proto_to_pydantic for a type it cannot tell"
    if named.value in READ_BY_THE_READER:
        return f"calls proto_to_pydantic for {named.value}"
    return None


def outside_the_reader(root: Path) -> list[str]:
    """Each conversion of a record, a manifest or a health outside the reader, as file:line."""
    found: list[str] = []
    for path in sources(root):
        name = path.relative_to(root).as_posix()
        if name in READER_FILES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (why := _converts(node)) is not None:
                found.append(f"{name}:{node.lineno}: {why}")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    renamed = alias.asname not in (None, alias.name)
                    if renamed and alias.name in CONVERTERS | {"proto_to_pydantic"}:
                        found.append(
                            f"{name}:{node.lineno}: imports {alias.name} as {alias.asname}"
                        )
    return sorted(found)


def test_no_door_converts_but_through_the_reader() -> None:
    found = outside_the_reader(REPO_ROOT)
    assert found == [], "read these through forge_core.link.reader:\n" + "\n".join(found)


def test_the_reader_and_the_converters_are_where_this_test_looks() -> None:
    """The files this test passes over are real, so the exception cannot hide a door."""
    for name in READER_FILES:
        assert (REPO_ROOT / name).is_file(), name
    assert len(sources(REPO_ROOT)) > 300  # forge-core, the hub and the modules were all read


def test_a_planted_call_is_caught(tmp_path: Path) -> None:
    """A copy of a door, made in a scratch folder, with a conversion planted in it: each is named
    by its file and line. The tree itself is never touched."""
    door = "forge-hub/src/python/forge_hub/link/hub_ingest.py"
    copy = tmp_path / door
    copy.parent.mkdir(parents=True)
    text = (REPO_ROOT / door).read_text(encoding="utf-8")
    lines = text.count("\n")
    planted = (
        "\n\ndef _planted(raw, message, kind):\n"
        '    proto_to_pydantic(raw, "ContextualRecord")\n'
        '    proto_to_pydantic(raw, target_type="AdapterManifest")\n'
        "    proto_to_pydantic(raw, kind)\n"
        "    bridge.proto_to_health(message)\n"
        "    from forge_core.link.proto_bridge import proto_to_manifest as decode\n"
        '    proto_to_pydantic(raw, "DataContract")\n'
    )
    copy.write_text(text + planted, encoding="utf-8")
    module = tmp_path / "forge-modules/forge-x/src/python/forge_x/door.py"
    module.parent.mkdir(parents=True)
    module.write_text("def read(m):\n    return _proto_to_record_value(m)\n", encoding="utf-8")

    assert outside_the_reader(tmp_path) == sorted(
        [
            f"{door}:{lines + 4}: calls proto_to_pydantic for ContextualRecord",
            f"{door}:{lines + 5}: calls proto_to_pydantic for AdapterManifest",
            f"{door}:{lines + 6}: calls proto_to_pydantic for a type it cannot tell",
            f"{door}:{lines + 7}: calls proto_to_health",
            f"{door}:{lines + 8}: imports proto_to_manifest as decode",
            "forge-modules/forge-x/src/python/forge_x/door.py:2: calls _proto_to_record_value",
        ]
    )
