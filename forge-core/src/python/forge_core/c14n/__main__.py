"""Hold the reader to the vectors, with the standard library only.

``python -m forge_core.c14n hold forge-core/src/go/c14n/testdata``

The suite runs on the Python CI installs; this runs on any other with nothing installed but
Python, so CI holds the same reader to every vector on a second version (the admission
record's §13; the owner, 2026-12-09). It checks what the Go tests check: each boundary vector,
each boundary character's literal file, every block of characters in both spellings remade
from the rule ``chars.json`` states, and every generated document. It prints one line per file
with what it held, and stops at the first row that differs, naming the file, the row, what the
vector holds and what the reader gives, with exit status 1.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from forge_core import c14n

#: The limits every vector file states, as the reader has them.
LIMITS = {
    "bytes": c14n.LIMITS.bytes,
    "depth": c14n.LIMITS.depth,
    "integer_digits": c14n.LIMITS.integer_digits,
    "significant_digits": c14n.LIMITS.significant_digits,
    "smallest_decimal": "0.0001",
    "decimals_below": "10000000000000000",
}


class Differs(Exception):  # noqa: N818  (it names what was found, as the causes do)
    """The first row whose answer is not the one its vector holds."""


def hold(folder: Path) -> list[str]:
    """One line per vector file with what was held; :class:`Differs` at the first row that
    differs."""
    vectors = _file(folder, "vectors.json")
    rows = vectors["vectors"]
    for row in rows:
        _same(f"vectors.json: row {row['name']!r}", row, _input(row))
    named = {row["file"]: row for row in rows if "file" in row}
    files = sorted(path.name for path in (folder / "chars").glob("*.in"))
    for name in files:
        row = named.get(f"chars/{name}")
        if row is None:
            raise Differs(f"chars/{name}: no row of vectors.json names it")
        data = (folder / "chars" / name).read_bytes()
        if data != _input(row):
            raise Differs(
                f"chars/{name}: expected the input of row {row['name']!r}, given other bytes"
            )
        _same(f"chars/{name}", row, data)
    if len(files) != len(named):
        missing = sorted(set(named) - {f"chars/{name}" for name in files})
        raise Differs(f"chars/: expected the files {missing}, given none")
    chars = _file(folder, "chars.json")
    size = chars["block_size"]
    for index, raw_digest, escaped_digest, canonical_digest in chars["blocks"]:
        where = f"chars.json: block {index} (U+{index * size:04X})"
        raw, escaped = _block(index, size)
        for spelling, data, digest in (
            ("raw", raw, raw_digest),
            ("escaped", escaped, escaped_digest),
        ):
            if hashlib.sha256(data).hexdigest() != digest:
                raise Differs(
                    f"{where}, {spelling}: the input made from the rule is not the generator's"
                )
            answer = _answer(data)
            given = answer.get("digest", answer)
            if given != canonical_digest:
                raise Differs(f"{where}, {spelling}: expected {canonical_digest}, given {given}")
    generated = _file(folder, "generated.json")
    for number, row in enumerate(generated["documents"]):
        _same(f"generated.json: document {number}", row, _input(row))
    accepted = sum("digest" in row for row in generated["documents"])
    return [
        f"vectors.json: {len(rows)} rows held",
        f"chars/: {len(files)} files held",
        f"chars.json: {len(chars['blocks'])} blocks of {size} held, raw and escaped",
        f"generated.json: {len(generated['documents'])} documents held "
        f"({accepted} accepted, {len(generated['documents']) - accepted} refused, "
        f"seed {generated['seed']})",
    ]


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "hold":
        sys.stderr.write("usage: python -m forge_core.c14n hold <the vectors' folder>\n")
        return 2
    version = sys.version.split()[0]
    try:
        lines = hold(Path(argv[1]))
    except Differs as difference:
        sys.stdout.write(f"python {version}: differs: {difference}\n")
        return 1
    for line in lines:
        sys.stdout.write(f"python {version}: {line}\n")
    return 0


def _file(folder: Path, name: str) -> dict[str, Any]:
    document = json.loads((folder / name).read_text(encoding="ascii"))
    if document.get("limits") != LIMITS:
        raise Differs(f"{name}: limits: expected {LIMITS}, given {document.get('limits')}")
    return document


def _input(row: dict[str, Any]) -> bytes:
    if "input" in row:
        return base64.b64decode(row["input"])
    head, run, count, tail = row["input_parts"]
    return base64.b64decode(head) + bytes([run]) * count + base64.b64decode(tail)


def _answer(data: bytes) -> dict[str, Any]:
    try:
        document = c14n.read(data)
    except c14n.Refused as refused:
        return {"cause": refused.cause}
    return {
        "canonical": document.canonical.decode("ascii"),
        "digest": document.digest,
        "spec_hash": document.spec_hash,
    }


def _same(where: str, row: dict[str, Any], data: bytes) -> None:
    expected = {
        key: row[key] for key in ("cause", "canonical", "digest", "spec_hash") if key in row
    }
    given = _answer(data)
    if "canonical" not in expected:
        given.pop("canonical", None)
    if given != expected:
        raise Differs(f"{where}: expected {expected}, given {given}")


def _block(index: int, size: int) -> tuple[bytes, bytes]:
    """A block's two inputs, made from the rule ``chars.json`` states."""
    raw, escaped = ['{"s":"'], ['{"s":"']
    for code in range(index * size, (index + 1) * size):
        if 0xD800 <= code <= 0xDFFF:
            continue
        if code < 0x20:
            raw.append(f"\\u{code:04X}")
        else:
            raw.append({0x22: '\\"', 0x5C: "\\\\"}.get(code, chr(code)))
        if code <= 0xFFFF:
            escaped.append(f"\\u{code:04X}")
        else:
            high, low = 0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)
            escaped.append(f"\\u{high:04X}\\u{low:04X}")
    raw.append('"}')
    escaped.append('"}')
    return "".join(raw).encode("utf-8"), "".join(escaped).encode("ascii")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
