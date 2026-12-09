"""Each rule's check can fail: a reader broken on purpose is caught by the vectors (FB-478).

A check that has never been seen failing proves nothing (FB-278). Each case below breaks the
real reader in one way (a fault a careless implementation in any language could have, or one
the definition rules out) and the boundary vectors of ``vectors.json`` must then give at
least one answer other than the one they hold. These, with the run of Python against Go on the
generated documents, are why the design took no adversarial review (the owner, 2026-12-08).

"Sort by UTF-16 units" is not among them: keys are ASCII, so it cannot differ from byte order.

**Each test reads with nothing kept.** The reader keeps the reading of bytes it has read. A
reading the real reader kept would be given to a broken one, whose fault would then never
show; and a reading a broken reader kept would be given to the real one afterwards. Both
happened here between the day the readings were first kept and the blast-radius check of
FB-478: fourteen of the 22 faults below were no longer caught by any vector, and every test still
passed, because the first fault to run left wrong readings behind that every later test then
counted as its own catch. So each test has an empty store of its own, a fault is set only
when that store is empty, and a writer that fails on a kept reading is caught like a reader.
"""

from __future__ import annotations

import base64
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from forge_core import c14n
from forge_core.c14n import reader

VECTORS = Path(__file__).resolve().parents[2] / "src" / "go" / "c14n" / "testdata" / "vectors.json"


def rows() -> list[dict[str, Any]]:
    return json.loads(VECTORS.read_text(encoding="ascii"))["vectors"]


def input_of(row: dict[str, Any]) -> bytes:
    if "input" in row:
        return base64.b64decode(row["input"])
    head, run, count, tail = row["input_parts"]
    return base64.b64decode(head) + bytes([run]) * count + base64.b64decode(tail)


def answer(data: bytes) -> dict[str, Any]:
    try:
        document = c14n.read(data)
        # The bytes and the hashes are made when they are asked for, so a broken writer
        # fails here and not in the reading.
        found = {"digest": document.digest, "spec_hash": document.spec_hash}
        if len(document.canonical) <= 4096:
            found["canonical"] = document.canonical.decode("ascii")
    except c14n.Refused as refused:
        return {"cause": refused.cause}
    except Exception as exc:  # a broken reader or writer that crashes is caught as surely
        return {"crash": type(exc).__name__}
    return found


def changed() -> list[str]:
    found = []
    for row in rows():
        held = {
            key: row[key] for key in ("cause", "canonical", "digest", "spec_hash") if key in row
        }
        if answer(input_of(row)) != held:
            found.append(row["name"])
    return found


real_number = reader._Text.number
real_key = reader._Text.key
real_scalar = reader._Text.scalar
real_write = reader.write
real_wide = reader._wide
real_read_tree = reader.read_tree
ESCAPES = reader._ASCII_ESCAPES


def literal(text: reader._Text, start: int) -> str:
    return text.text[start : text.at]


def go_shortest_g(text: str) -> str:
    """Go's ``strconv.FormatFloat(x, 'g', -1, 64)``: an exponent from 10^6 and below 10^-4,
    no point for a whole number (Go 1.26.1, ``internal/strconv/ftoa.go``)."""
    shortest = Decimal(repr(float(text)))
    if not shortest:
        return "0"
    sign, digits, power = shortest.normalize().as_tuple()
    exponent = len(digits) + int(power) - 1
    if -4 <= exponent < 6:
        return format(shortest.normalize(), "f")
    lead = str(digits[0]) + ("." + "".join(map(str, digits[1:])) if len(digits) > 1 else "")
    return f"{'-' if sign else ''}{lead}e{'+' if exponent >= 0 else '-'}{abs(exponent):02d}"


def through_go(self: reader._Text) -> reader.Node:
    node = real_number(self)
    return (reader.DECIMAL, go_shortest_g(node[1])) if node[0] == reader.DECIMAL else node


def zeros_kept(self: reader._Text) -> reader.Node:
    start = self.at
    node = real_number(self)
    return (reader.DECIMAL, literal(self, start)) if node[0] == reader.DECIMAL else node


def minus_counted(self: reader._Text) -> reader.Node:
    start = self.at
    node = real_number(self)
    if node[0] == reader.INTEGER and len(literal(self, start)) > 15:
        raise self.refuse("integer-too-long", start)
    return node


def zeros_counted(self: reader._Text) -> reader.Node:
    start = self.at
    node = real_number(self)
    digits = literal(self, start).replace("-", "").replace(".", "").lstrip("0")
    if node[0] == reader.DECIMAL and len(digits) > 15:
        raise self.refuse("decimal-too-long", start)
    return node


def range_first(self: reader._Text) -> reader.Node:
    start = self.at
    try:
        return real_number(self)
    except reader.Refused as refused:
        whole = literal(self, start).lstrip("-").partition(".")[0]
        if refused.cause == "decimal-too-long" and len(whole) > 16:
            raise self.refuse("number-out-of-range", start) from None
        raise


def exponent_accepted(self: reader._Text) -> reader.Node:
    start = self.at
    try:
        return real_number(self)
    except reader.Refused as refused:
        if refused.cause != "number-has-exponent":
            raise
        return (reader.DECIMAL, repr(float(literal(self, start))))


def negative_zero_as_zero(self: reader._Text) -> reader.Node:
    try:
        return real_number(self)
    except reader.Refused as refused:
        if refused.cause != "negative-zero":
            raise
        return (reader.INTEGER, "0")


def duplicates_allowed(self: reader._Text, frame: list[Any]) -> None:
    frame[2].clear()
    real_key(self, frame)


def nan_as_null(self: reader._Text) -> reader.Node:
    if self.text.startswith("NaN", self.at):
        self.at += 3
        return (reader.LITERAL, "null")
    return real_scalar(self)


LONE = re.compile(
    rb"\\u[dD][89abAB][0-9a-fA-F]{2}(?!\\u[dD][c-fC-F][0-9a-fA-F]{2})"
    rb"|(?<!\\u[dD][89abAB][0-9a-fA-F]{2})\\u[dD][c-fC-F][0-9a-fA-F]{2}"
)


def lone_as_replacement(data: bytes) -> reader.Node:
    return real_read_tree(LONE.sub(rb"\\ufffd", data))


def only_spec_hash(node: reader.Node, name: str) -> reader.Node:
    kind, members = node
    kept = []
    for key, child in members:
        if key == name and child[0] == reader.OBJECT:
            child = (reader.OBJECT, [m for m in child[1] if m[0] != "spec_hash"])
        kept.append((key, child))
    return (kind, kept)


NUMBER = (reader._Text, "number")
BOM = b"\xef\xbb\xbf"

#: What each break sets: (object, attribute, value).
BREAKS: dict[str, tuple[Any, str, Any]] = {
    "keys left in the order read": (reader, "sorted", lambda items, key: list(items)),
    "keys sorted ignoring case": (reader, "_key", lambda member: member[0].lower()),
    "U+007F left as it is": (reader, "_ASCII_ESCAPES", {**ESCAPES, 0x7F: "\x7f"}),
    "the solidus escaped": (reader, "_ASCII_ESCAPES", {**ESCAPES, 0x2F: "\\/"}),
    "hex in upper case": (reader, "_wide", lambda code: "\\u" + real_wide(code)[2:].upper()),
    "non-ASCII written as UTF-8 (MDEMG's form)": (reader, "_wide", chr),
    "decimals through Go's shortest 'g'": (*NUMBER, through_go),
    "trailing zeros kept": (*NUMBER, zeros_kept),
    "an integer's minus counted as a digit": (*NUMBER, minus_counted),
    "trailing zeros counted as significant": (*NUMBER, zeros_counted),
    "the range checked before the significant digits": (*NUMBER, range_first),
    "an exponent accepted": (*NUMBER, exponent_accepted),
    "a negative zero written as 0": (*NUMBER, negative_zero_as_zero),
    "a key twice accepted": (reader._Text, "key", duplicates_allowed),
    "NaN read as null": (reader._Text, "scalar", nan_as_null),
    "the nesting limit one too low": (reader, "MAX_DEPTH", 31),
    "the size limit one too low": (reader, "MAX_BYTES", c14n.LIMITS.bytes - 1),
    "the integer limit one too high": (reader, "MAX_INTEGER_DIGITS", 16),
    "a byte-order mark skipped": (
        c14n,
        "read_tree",
        lambda data: real_read_tree(data.removeprefix(BOM)),
    ),
    "a lone surrogate read as U+FFFD": (c14n, "read_tree", lone_as_replacement),
    "white space after a comma": (
        c14n,
        "write",
        lambda node: real_write(node).replace(b",", b", "),
    ),
    "the spec hash leaving out only integrity.spec_hash": (c14n, "without_member", only_spec_hash),
}


@pytest.fixture(autouse=True)
def nothing_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty store of readings for this test alone; the real one is put back after it."""
    monkeypatch.setattr(c14n, "_kept", c14n._Kept(c14n.KEPT_BYTES))


def test_the_real_reader_gives_every_answer_the_vectors_hold() -> None:
    assert changed() == []


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_a_reader_broken_in_one_way_is_caught_by_the_vectors(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, attribute, value = BREAKS[name]
    assert len(c14n._kept) == 0, "a kept reading would hide the fault"
    monkeypatch.setattr(target, attribute, value, raising=False)
    assert changed(), f"no vector caught: {name}"


def test_a_reading_the_real_reader_kept_would_hide_a_broken_writer() -> None:
    """Why each test above starts with nothing kept: the fault is real and the vectors catch
    it, and with the real reader's readings still kept no vector does."""
    target, attribute, value = BREAKS["keys left in the order read"]
    assert changed() == []  # the real reader, whose readings are now kept
    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(target, attribute, value, raising=False)
        assert changed() == []  # hidden
        broken.setattr(c14n, "_kept", c14n._Kept(c14n.KEPT_BYTES))
        assert changed()  # caught once nothing is kept
