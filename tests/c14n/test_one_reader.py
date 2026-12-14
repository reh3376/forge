"""One reader and one writer: no other place in Forge writes the hash form or reads a governed
document (FB-476, FB-478).

The form was written in four places (the shared runner and three in the hub) and every
governed document was read by ``json.loads``, which takes a key written twice and ``NaN``.
Now ``forge_core.c14n`` is the one reader and the one writer (the admission record's §13, law
5), and this test keeps it so, over the Python source of forge-core, the hub and every module:

* **The form is written nowhere else.** No ``json.dumps`` with both ``sort_keys=True`` and
  the compact separators, and no definition of the old writers, outside ``forge_core/c14n``.
* **A governed document is read nowhere else.** In the modules that read governed documents,
  every ``json.load``, ``json.loads``, ``JSONDecoder`` and ``model_validate_json`` is a site
  named below with the reason it is not such a reading. A new one fails here until it goes
  through ``forge_core.c14n`` or is named, with its reason.
"""

from __future__ import annotations

import ast
import subprocess

from forge_core.fxts import locations

ROOT = locations.REPO_ROOT
#: The modules that read governed documents, by the start of their path.
READERS = (
    "forge-core/src/python/forge_core/fxts/",
    "forge-core/src/python/forge_core/trust/",
    "forge-core/src/python/forge_core/releases.py",
    "forge-core/src/python/forge_core/agreement.py",
    "forge-core/src/python/forge_core/release_authoring.py",
    "forge-hub/src/python/forge_hub/cli/governance.py",
    "forge-hub/src/python/forge_hub/admission.py",
    "forge-hub/src/python/forge_hub/context/calendar.py",
    "forge-hub/src/python/forge_hub/registry/",
    "forge-hub/src/python/forge_hub/conformance.py",
)
#: (file, function) -> why that site is not a reading of a governed document for a hash.
NOT_A_GOVERNED_READING = {
    ("forge-hub/src/python/forge_hub/cli/governance.py", "render_integrity"): (
        "locates the integrity block in a file's text to rewrite it in place; it hashes nothing"
    ),
    ("forge-hub/src/python/forge_hub/cli/governance.py", "_carries_a_spec_hash"): (
        "sniffs a file outside the governed folders for a stray spec hash; it must look at "
        "any file, and hashes nothing"
    ),
    ("forge-core/src/python/forge_core/fxts/fvts/renderer.py", "load_golden_messages"): (
        "golden messages of the view contract are test data, not a governed document"
    ),
    ("forge-hub/src/python/forge_hub/conformance.py", "load_fixture"): (
        "the conformance kit's fixtures are samples, not governed documents"
    ),
    ("forge-hub/src/python/forge_hub/context/calendar.py", "Calendars.load"): (
        "validates the strict reader's canonical bytes: the calendar is a strict model, so it "
        "is built from the JSON the reader accepted, not from Python values"
    ),
    (
        "forge-hub/src/python/forge_hub/registry/postgres_store.py",
        "PostgresSchemaStore._row_to_metadata",
    ): ("reads back what the hub's own store wrote; the schema was read strictly when it came in"),
}
OLD_WRITERS = {"canonical_json_bytes", "sha256_hex_obj", "sha256_hex"}
READING = {"load", "loads", "JSONDecoder", "raw_decode", "model_validate_json"}


def sources() -> list[str]:
    done = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "*.py"], capture_output=True, text=True, check=True
    )
    return [
        name
        for name in done.stdout.split()
        if "/src/python/" in name and "/tests/" not in name and "proto_gen" not in name
    ]


def sites(name: str) -> list[tuple[str, int, str, str]]:
    """(function, line, what, detail) for every call this test looks at in one file."""
    tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
    found = []
    stack: list[tuple[ast.AST, str]] = [(tree, "")]
    while stack:
        node, where = stack.pop()
        for child in ast.iter_child_nodes(node):
            inner = where
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = f"{where}.{child.name}" if where else child.name
                if child.name in OLD_WRITERS:
                    found.append((inner, child.lineno, "defines", child.name))
            if isinstance(child, ast.Call):
                found += call_site(child, where)
            stack.append((child, inner))
    return found


def call_site(call: ast.Call, where: str) -> list[tuple[str, int, str, str]]:
    target = call.func
    name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
    owner = (
        target.value.id
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
        else ""
    )
    if owner == "json" and name == "dumps":
        keywords = {k.arg: k.value for k in call.keywords}
        compact = keywords.get("separators")
        sorts = isinstance(keywords.get("sort_keys"), ast.Constant) and keywords["sort_keys"].value
        if sorts and isinstance(compact, ast.Tuple) and ast.literal_eval(compact) == (",", ":"):
            return [(where, call.lineno, "writes", "the canonical recipe")]
    if name in READING and (owner == "json" or name in {"raw_decode", "model_validate_json"}):
        return [(where, call.lineno, "reads", name)]
    if name == "JSONDecoder":
        return [(where, call.lineno, "reads", name)]
    return []


def test_no_other_place_writes_the_form() -> None:
    found = []
    for name in sources():
        if name.startswith("forge-core/src/python/forge_core/c14n/"):
            continue
        found += [
            f"{name}:{line} {where}: {what} {detail}"
            for where, line, what, detail in sites(name)
            if what in {"writes", "defines"}
        ]
    assert found == [], "\n".join(found)


def test_no_other_place_reads_a_governed_document() -> None:
    found = []
    for name in sources():
        if not name.startswith(READERS):
            continue
        for where, line, what, detail in sites(name):
            if what == "reads" and (name, where) not in NOT_A_GOVERNED_READING:
                found.append(f"{name}:{line} {where}: {detail}")
    assert found == [], "\n".join(found)


def test_every_named_exception_is_still_a_site() -> None:
    """A named site that no longer exists is removed from the list, so it cannot hide a new one."""
    present = {
        (name, where) for name in sources() for where, _, what, _ in sites(name) if what == "reads"
    }
    assert set(NOT_A_GOVERNED_READING) <= present, set(NOT_A_GOVERNED_READING) - present
