"""The vectors of ``sha256-c14n-v1``: what every implementation is held to (FB-478).

The definition (``forge-core/docs/fxts/sha256-c14n-v1.md``) says the vectors decide where its
text and a program disagree. This module writes them, and its tests say they are current:

* ``vectors.json``: each rule at its boundaries, with its answer declared here by hand,
  apart from the code under test: the canonical bytes, or the one cause;
* ``chars/``: the boundary characters as small literal files, raw and escaped;
* ``chars.json``: every scalar value, in blocks of 4,096, in both spellings (raw and escaped),
  with the digest of each spelling and of the canonical bytes, so a mismatch names the block
  and says whether the generator or the writer differs. Another repository reproduces the
  blocks from the rule stated in the file;
* ``generated.json``: 500 documents within the limits and 500 with one fault each, from a
  fixed seed, with Python's answer for each. Go is held to them.

Every accepted document is also written by Python's own ``json`` module, the writer every
stored hash was made with, and must give the same bytes: a witness from outside the reader.

Each file states the limits it holds. Write them after a change (the reader, a rule, a
vector)::

    uv run python forge-core/tests/c14n/test_vectors.py
"""

from __future__ import annotations

import base64
import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

import pytest

from forge_core import c14n

TESTDATA = Path(__file__).resolve().parents[2] / "src" / "go" / "c14n" / "testdata"
REGENERATE = "uv run python forge-core/tests/c14n/test_vectors.py"
LIMITS = {
    "bytes": c14n.LIMITS.bytes,
    "depth": c14n.LIMITS.depth,
    "integer_digits": c14n.LIMITS.integer_digits,
    "significant_digits": c14n.LIMITS.significant_digits,
    "smallest_decimal": "0.0001",
    "decimals_below": "10000000000000000",
}
SAME = "="  # the canonical bytes are the input itself
SHORT = 4096  # a row records canonical bytes as text up to this length
BOM = b"\xef\xbb\xbf"
BLOCK = 4096
SEED, ACCEPTED, REFUSED = 478, 500, 500


def _sized(size: int) -> bytes:
    return b'{"a":"' + b"x" * (size - 8) + b'"}'


def _deep(depth: int) -> str:
    return '{"a":' + "[" * (depth - 1) + "]" * (depth - 1) + "}"


def _number(text: str) -> str:
    return '{"a":' + text + "}"


MAX = c14n.LIMITS.bytes

#: (rule, name, input, answer): the canonical bytes as text, SAME, or "!" and the cause.
BOUNDARY: list[tuple[str, str, bytes | str, str]] = [
    ("size", "exactly the limit", _sized(MAX), SAME),
    ("size", "one byte over the limit", _sized(MAX + 1), "!document-too-large"),
    ("bom", "a byte-order mark", BOM + b"{}", "!byte-order-mark"),
    ("utf8", "a stray continuation byte", b'{"a":"\x80"}', "!not-utf8"),
    ("utf8", "an overlong solidus", b'{"a":"\xc0\xaf"}', "!not-utf8"),
    ("utf8", "an encoded surrogate", b'{"a":"\xed\xa0\x80"}', "!not-utf8"),
    ("utf8", "above U+10FFFF", b'{"a":"\xf4\x90\x80\x80"}', "!not-utf8"),
    ("utf8", "a truncated sequence", b'{"a":"\xe2\x82"}', "!not-utf8"),
    ("shape", "nothing", "", "!not-json"),
    ("shape", "white space only", " \n", "!not-json"),
    ("shape", "an array", "[]", "!top-level-not-object"),
    ("shape", "a string", '"a"', "!top-level-not-object"),
    ("shape", "a letter", "x", "!top-level-not-object"),
    ("shape", "data after the object", "{}x", "!not-json"),
    ("shape", "two objects", "{},{}", "!not-json"),
    ("shape", "a trailing comma", '{"a":1,}', "!not-json"),
    ("shape", "a missing colon", '{"a" 1}', "!not-json"),
    ("shape", "a no-break space between tokens", '{"a":\u00a01}', "!not-json"),
    ("shape", "a form feed between tokens", '{"a":\f1}', "!not-json"),
    (
        "shape",
        "the four white spaces",
        '\t{ "b" : [ 1 , 2 ] ,\n\r"a" : "x" } \n',
        '{"a":"x","b":[1,2]}',
    ),
    ("shape", "empty object", "{}", SAME),
    ("shape", "empty containers", '{"a":[],"b":{}}', SAME),
    ("depth", "depth 32", _deep(32), SAME),
    ("depth", "depth 33", _deep(33), "!too-deep"),
    ("string", "a raw U+001F", '{"a":"\x1f"}', "!not-json"),
    ("string", "an unknown escape", '{"a":"\\x"}', "!not-json"),
    ("string", "a malformed \\u", '{"a":"\\u12G4"}', "!not-json"),
    ("string", "an unterminated string", '{"a":"x', "!not-json"),
    ("string", "a raw U+007F", '{"a":"\x7f"}', '{"a":"\\u007f"}'),
    ("string", "upper-case hex", '{"a":"\\u00E9"}', '{"a":"\\u00e9"}'),
    ("string", "a raw e-acute", '{"a":"\u00e9"}', '{"a":"\\u00e9"}'),
    ("string", "an escaped solidus", '{"a":"\\/"}', '{"a":"/"}'),
    (
        "string",
        "every short escape",
        '{"a":"\\"\\\\\\/\\b\\f\\n\\r\\t"}',
        '{"a":"\\"\\\\/\\b\\f\\n\\r\\t"}',
    ),
    ("string", "U+000B", '{"a":"\\u000B"}', '{"a":"\\u000b"}'),
    ("string", "U+10FFFF as a pair", '{"a":"\\uDBFF\\uDFFF"}', '{"a":"\\udbff\\udfff"}'),
    ("string", "U+10FFFF raw", '{"a":"\U0010ffff"}', '{"a":"\\udbff\\udfff"}'),
    ("surrogate", "a high alone", '{"a":"\\ud800"}', "!lone-surrogate"),
    ("surrogate", "a low alone", '{"a":"\\udc00"}', "!lone-surrogate"),
    ("surrogate", "a high, then A", '{"a":"\\ud800\\u0041"}', "!lone-surrogate"),
    ("surrogate", "two highs", '{"a":"\\ud800\\ud800"}', "!lone-surrogate"),
    ("surrogate", "a low, then a high", '{"a":"\\udc00\\ud800"}', "!lone-surrogate"),
    ("surrogate", "a high, then a short escape", '{"a":"\\ud800\\u12"}', "!lone-surrogate"),
    ("surrogate", "a high at the end of the text", '{"a":"\\ud800', "!lone-surrogate"),
    ("key", "a raw e-acute key", '{"\u00e9":1}', "!key-not-ascii"),
    ("key", "an escaped e-acute key", '{"\\u00e9":1}', "!key-not-ascii"),
    ("key", "a U+007F key", '{"\\u007f":1}', SAME),
    ("key", "a U+0000 key", '{"\\u0000":1}', SAME),
    ("key", "a key twice", '{"a":1,"a":2}', "!duplicate-key"),
    ("key", "a key twice, once escaped", '{"a":1,"\\u0061":2}', "!duplicate-key"),
    ("key", "one key in two objects", '{"a":{"a":1},"b":{"a":2}}', SAME),
    (
        "key",
        "the order of keys",
        '{"b":1,"a":2,"A":3,"_":4,"aa":5,"":6,"~":7}',
        '{"":6,"A":3,"_":4,"a":2,"aa":5,"b":1,"~":7}',
    ),
    (
        "literal",
        "the three literals",
        '{"t":true,"f":false,"n":null}',
        '{"f":false,"n":null,"t":true}',
    ),
    ("literal", "True", '{"a":True}', "!not-json"),
    ("literal", "nul", '{"a":nul}', "!not-json"),
    ("literal", "nan", '{"a":nan}', "!not-json"),
    ("literal", "NaN", '{"a":NaN}', "!non-number"),
    ("literal", "Infinity", '{"a":Infinity}', "!non-number"),
    ("literal", "-Infinity", '{"a":-Infinity}', "!non-number"),
    ("number", "a leading zero", _number("01"), "!not-json"),
    ("number", "a point with no digits", _number("1."), "!not-json"),
    ("number", "a point first", _number(".5"), "!not-json"),
    ("number", "a minus alone", _number("-"), "!not-json"),
    ("number", "a plus", _number("+1"), "!not-json"),
    ("number", "an exponent with no digits", _number("1e"), "!not-json"),
    ("number", "an exponent", _number("1e5"), "!number-has-exponent"),
    ("number", "a capital, signed exponent", _number("1E-5"), "!number-has-exponent"),
    ("number", "-0", _number("-0"), "!negative-zero"),
    ("number", "-0.0", _number("-0.0"), "!negative-zero"),
    ("number", "-0.000", _number("-0.000"), "!negative-zero"),
    ("number", "0", _number("0"), SAME),
    ("number", "0.0", _number("0.0"), SAME),
    ("number", "0.000", _number("0.000"), '{"a":0.0}'),
    ("number", "15 digits", _number("999999999999999"), SAME),
    ("number", "16 digits", _number("1000000000000000"), "!integer-too-long"),
    ("number", "15 digits, negative", _number("-999999999999999"), SAME),
    ("number", "16 digits, negative", _number("-1000000000000000"), "!integer-too-long"),
    ("number", "100", _number("100"), SAME),
    ("number", "100.0", _number("100.0"), SAME),
    ("number", "1.50", _number("1.50"), '{"a":1.5}'),
    ("number", "10.0", _number("10.0"), SAME),
    ("number", "2.0", _number("2.0"), SAME),
    ("number", "1000000.0", _number("1000000.0"), SAME),
    ("number", "847.3", _number("847.3"), SAME),
    ("number", "1.065", _number("1.065"), SAME),
    ("number", "15 significant digits", _number("123456789012345.0"), SAME),
    ("number", "16 significant digits", _number("1234567890123456.0"), "!decimal-too-long"),
    ("number", "one significant digit, many zeros", _number("1.0000000000000000000"), '{"a":1.0}'),
    ("number", "15 significant digits, small", _number("0.000123456789012345"), SAME),
    ("number", "the smallest decimal", _number("0.0001"), SAME),
    ("number", "below the smallest", _number("0.00009"), "!number-out-of-range"),
    ("number", "below the smallest, negative", _number("-0.00009"), "!number-out-of-range"),
    ("number", "the largest decimal of 15 digits", _number("9999999999999990.0"), SAME),
    ("number", "10^16", _number("10000000000000000.0"), "!number-out-of-range"),
    (
        "order",
        "over the limit, with a byte-order mark",
        BOM + _sized(MAX - 2),
        "!document-too-large",
    ),
    ("order", "a byte-order mark, then bad UTF-8", BOM + b'{"a":"\xff"}', "!byte-order-mark"),
    ("order", "a syntax fault, then bad UTF-8", b'{x "\xff"}', "!not-utf8"),
    ("order", "an array holding NaN", "[NaN]", "!top-level-not-object"),
    ("order", "depth 33 never closed", '{"a":' + "[" * 32, "!too-deep"),
    ("order", "an exponent on a negative zero", _number("-0e0"), "!number-has-exponent"),
    ("order", "an exponent on 16 digits", _number("1234567890123456e0"), "!number-has-exponent"),
    (
        "order",
        "17 significant digits at 10^16",
        _number("12345678901234567.0"),
        "!decimal-too-long",
    ),
    ("order", "a non-ASCII key twice", '{"\u00e9":1,"\u00e9":2}', "!key-not-ascii"),
    ("order", "a lone surrogate in a key", '{"\\ud800":1}', "!lone-surrogate"),
    ("order", "a key twice, then NaN", '{"a":1,"a":NaN}', "!duplicate-key"),
    ("order", "a non-ASCII key holding an exponent", '{"\u00e9":1e5}', "!key-not-ascii"),
]

#: (name, input, the canonical bytes of the document without its top-level integrity member).
SPEC_HASH: list[tuple[str, str, str]] = [
    ("integrity is an object", '{"b":1,"integrity":{"spec_hash":"x"},"a":2}', '{"a":2,"b":1}'),
    ("integrity is a string", '{"b":1,"integrity":"x","a":2}', '{"a":2,"b":1}'),
    ("a nested integrity stays", '{"b":{"integrity":1},"a":2}', '{"a":2,"b":{"integrity":1}}'),
    ("no integrity", '{"b":1,"a":2}', '{"a":2,"b":1}'),
]

#: The boundary characters, each as a small literal file in both spellings.
CHARS = (
    0x0000, 0x0008, 0x0009, 0x000A, 0x000B, 0x000C, 0x000D, 0x001F, 0x0020, 0x0022, 0x002F,
    0x005C, 0x007E, 0x007F, 0x0080, 0x00FF, 0x07FF, 0x0800, 0xD7FF, 0xE000, 0xFFFD, 0xFFFE,
    0xFFFF, 0x10000, 0x10FFFF,
)  # fmt: skip


def as_bytes(data: bytes | str) -> bytes:
    return data if isinstance(data, bytes) else data.encode("utf-8")


def witness(data: bytes) -> bytes:
    """Python's own ``json`` module's bytes for an accepted document: how every stored hash
    was written before the reader existed."""
    value = json.loads(data.decode("utf-8"))
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return text.encode("ascii")


def answer(data: bytes, *, text: bool = True) -> dict[str, Any]:
    """What the reader gives for an input, as a vector row records it: the canonical bytes
    as text (unless ``text`` is False, or they are longer than :data:`SHORT`), their digest
    and the spec hash; or the cause."""
    try:
        document = c14n.read(data)
    except c14n.Refused as refused:
        return {"cause": refused.cause}
    row: dict[str, Any] = {"digest": document.digest, "spec_hash": document.spec_hash}
    if text and len(document.canonical) <= SHORT:
        row["canonical"] = document.canonical.decode("ascii")
    return row


def given(data: bytes) -> dict[str, Any]:
    """How a boundary row records its input: base64, or for a long input that is one run of
    a repeated byte with a little around it, its parts: ``[the bytes before the run in
    base64, the byte, how many times, the bytes after it in base64]``."""
    if len(data) <= SHORT:
        return {"input": _b64(data)}
    start = end = len(data) // 2
    while start > 0 and data[start - 1] == data[end]:
        start -= 1
    while end < len(data) and data[end] == data[start]:
        end += 1
    if start + len(data) - end > SHORT:
        msg = "a long boundary input is one run of a repeated byte"
        raise ValueError(msg)
    return {"input_parts": [_b64(data[:start]), data[start], end - start, _b64(data[end:])]}


def input_of(row: dict[str, Any]) -> bytes:
    if "input" in row:
        return base64.b64decode(row["input"])
    head, run, count, tail = row["input_parts"]
    return base64.b64decode(head) + bytes([run]) * count + base64.b64decode(tail)


def written(code: int) -> str:
    """How the definition's §4.1 writes one scalar value, restated here apart from the
    reader."""
    short = {0x22: '\\"', 0x5C: "\\\\", 0x08: "\\b", 0x09: "\\t", 0x0A: "\\n", 0x0C: "\\f"}
    short[0x0D] = "\\r"
    if code in short:
        return short[code]
    if 0x20 <= code <= 0x7E:
        return chr(code)
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    code -= 0x10000
    return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"


def raw_spelling(code: int) -> str:
    """The raw spelling of a character in a document: itself, except where JSON needs an
    escape (below U+0020, the quote and the backslash), written in upper-case hex."""
    if code < 0x20:
        return f"\\u{code:04X}"
    return {0x22: '\\"', 0x5C: "\\\\"}.get(code, chr(code))


def escaped_spelling(code: int) -> str:
    """The escaped spelling: ``\\uXXXX`` in upper-case hex, a pair above U+FFFF."""
    if code <= 0xFFFF:
        return f"\\u{code:04X}"
    code -= 0x10000
    return f"\\u{0xD800 + (code >> 10):04X}\\u{0xDC00 + (code & 0x3FF):04X}"


def block(index: int) -> tuple[bytes, bytes]:
    """Block ``index``'s two inputs: ``{"s":"..."}`` holding its scalar values in order."""
    codes = [c for c in range(index * BLOCK, (index + 1) * BLOCK) if not 0xD800 <= c <= 0xDFFF]
    raw = '{"s":"' + "".join(map(raw_spelling, codes)) + '"}'
    escaped = '{"s":"' + "".join(map(escaped_spelling, codes)) + '"}'
    return raw.encode("utf-8"), escaped.encode("ascii")


def block_row(index: int) -> list[Any]:
    raw, escaped = block(index)
    canonical = c14n.read(raw).canonical
    if c14n.read(escaped).canonical != canonical:
        msg = f"block {index}: the two spellings give different bytes"
        raise AssertionError(msg)
    return [
        index,
        hashlib.sha256(raw).hexdigest(),
        hashlib.sha256(escaped).hexdigest(),
        hashlib.sha256(canonical).hexdigest(),
    ]


def vectors_document() -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for rule, name, source, _ in BOUNDARY:
        data = as_bytes(source)
        rows.append({"rule": rule, "name": name, **given(data), **answer(data)})
    for name, source, _ in SPEC_HASH:
        data = as_bytes(source)
        rows.append({"rule": "spec-hash", "name": name, "input": _b64(data), **answer(data)})
    for code in CHARS:
        for spelling, make in (("raw", raw_spelling), ("esc", escaped_spelling)):
            data = ('{"s":"' + make(code) + '"}').encode("utf-8")
            rows.append(
                {
                    "rule": "char",
                    "name": f"U+{code:04X} {spelling}",
                    "file": f"chars/{char_file(code, spelling)}",
                    "input": _b64(data),
                    **answer(data),
                }
            )
    return {
        "about": "sha256-c14n-v1 at its boundaries: each input (base64) with its canonical "
        "bytes, digest and spec hash, or the one cause it is refused with. Written by "
        f"{REGENERATE}; do not edit by hand.",
        "limits": LIMITS,
        "vectors": rows,
    }


def char_file(code: int, spelling: str) -> str:
    return f"u+{code:04x}.{spelling}.in"


def chars_document() -> dict[str, Any]:
    return {
        "about": "Every scalar value of Unicode, in blocks of 4,096 code points (the "
        'surrogates left out), each block the document {"s":"..."} holding its values in '
        "order. Raw: each value as its UTF-8, except below U+0020 as \\uXXXX, the quote as "
        '\\" and the backslash as \\\\. Escaped: each value as \\uXXXX, a value above '
        "U+FFFF as its surrogate pair; hex digits in upper case in both. Each row: block, "
        "SHA-256 of the raw input, of the escaped input, and of the canonical bytes both "
        f"must give. Written by {REGENERATE}.",
        "limits": LIMITS,
        "block_size": BLOCK,
        "blocks": [block_row(index) for index in range(0x110000 // BLOCK)],
    }


def generated_document() -> dict[str, Any]:
    return {
        "about": f"{ACCEPTED} documents within the limits and {REFUSED} with one fault "
        f"each, from the seed {SEED}, with the answer of Forge's Python reader. Written by "
        f"{REGENERATE}.",
        "limits": LIMITS,
        "seed": SEED,
        "documents": [{"input": _b64(data), **answer(data, text=False)} for data in generate()],
    }


def generate() -> list[bytes]:
    """Seeded documents: never a set or a dict walked for its order, since a set's order
    follows the process's string hashing, which Python changes on every run."""
    rng = random.Random(SEED)
    accepted: list[bytes] = []
    while len(accepted) < ACCEPTED:
        data = _object(rng, 1).encode("utf-8")
        if "cause" not in answer(data):
            accepted.append(data)
    faults = (
        "NaN",
        "01",
        "1e5",
        "-0",
        "1234567890123456",
        "1234567890123456.0",
        "0.00001",
        '"\\ud800"',
        '"\x01"',
        "[" * 40,
    )
    refused: list[bytes] = []
    while len(refused) < REFUSED:
        text = _object(rng, 1)
        kind = rng.randrange(len(faults) + 5)
        colon = text.rfind(":")
        if kind < len(faults):
            if colon < 0:
                continue
            data = (text[: colon + 1] + faults[kind] + ',"zz":' + text[colon + 1 :]).encode()
        elif kind == len(faults):
            data = text.encode("utf-8").replace(b'"', b'"\xff', 1)
        elif kind == len(faults) + 1:
            data = text.replace("{", '{"k":1,"k":2,', 1).encode("utf-8")
        elif kind == len(faults) + 2:
            data = text.replace("{", '{"\u00e9":1,', 1).encode("utf-8")
        elif kind == len(faults) + 3:
            data = BOM + text.encode("utf-8")
        else:
            data = ("[" + text + "]").encode("utf-8")
        if "cause" in answer(data):
            refused.append(data)
    return accepted + refused


_POOL = (0x0, 0x1F, 0x20, 0x22, 0x2F, 0x5C, 0x7E, 0x7F, 0x80, 0xFF, 0x7FF, 0x800, 0xD7FF)
_POOL += (0xE000, 0xFFFD, 0xFFFF, 0x10000, 0x10FFFF)


def _string(rng: random.Random) -> str:
    chars = []
    for _ in range(rng.randrange(0, 12)):
        code = rng.choice(_POOL) if rng.random() < 0.4 else rng.randrange(0x110000)
        chars.append(chr(0x41 if 0xD800 <= code <= 0xDFFF else code))
    return json.dumps("".join(chars), ensure_ascii=rng.random() < 0.5)


def _digits(rng: random.Random, count: int) -> str:
    return str(rng.randrange(1, 10)) + "".join(str(rng.randrange(10)) for _ in range(count - 1))


def _decimal(rng: random.Random) -> str:
    body = _digits(rng, rng.randrange(1, 16))
    point = rng.randrange(-3, 17)
    if point <= 0:
        text = "0." + "0" * -point + body
    elif point >= len(body):
        text = body + "0" * (point - len(body)) + ".0"
    else:
        text = body[:point] + "." + body[point:]
    return ("-" if rng.random() < 0.3 else "") + text + "0" * rng.randrange(0, 3)


def _value(rng: random.Random, depth: int) -> str:
    draw = rng.random()
    if depth < c14n.LIMITS.depth and draw < 0.25:
        return _object(rng, depth + 1)
    if depth < c14n.LIMITS.depth and draw < 0.45:
        items = [_value(rng, depth + 1) for _ in range(rng.randrange(0, 5))]
        return "[" + ",".join(items) + "]"
    if draw < 0.65:
        return _string(rng)
    if draw < 0.78:
        return ("-" if rng.random() < 0.3 else "") + _digits(rng, rng.randrange(1, 16))
    if draw < 0.9:
        return _decimal(rng)
    return rng.choice(["true", "false", "null"])


def _object(rng: random.Random, depth: int) -> str:
    keys = list(
        dict.fromkeys(
            "".join(chr(rng.randrange(128)) for _ in range(rng.randrange(0, 6)))
            for _ in range(rng.randrange(0, 5))
        )
    )
    white = ("", "", " ", "\n", "\t", "\r\n  ")
    members = [
        f"{rng.choice(white)}{json.dumps(key)}{rng.choice(white)}:{_value(rng, depth)}"
        for key in keys
    ]
    return "{" + ",".join(members) + rng.choice(white) + "}"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _text(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=1, ensure_ascii=True) + "\n"


def char_files() -> dict[str, bytes]:
    return {
        char_file(code, spelling): ('{"s":"' + make(code) + '"}').encode("utf-8")
        for code in CHARS
        for spelling, make in (("raw", raw_spelling), ("esc", escaped_spelling))
    }


def write() -> None:
    (TESTDATA / "chars").mkdir(parents=True, exist_ok=True)
    (TESTDATA / "vectors.json").write_text(_text(vectors_document()), encoding="ascii")
    (TESTDATA / "chars.json").write_text(_text(chars_document()), encoding="ascii")
    (TESTDATA / "generated.json").write_text(_text(generated_document()), encoding="ascii")
    for name, data in char_files().items():
        (TESTDATA / "chars" / name).write_bytes(data)


def _stored(name: str) -> dict[str, Any]:
    path = TESTDATA / name
    assert path.is_file(), f"missing {name}; write the vectors: {REGENERATE}"
    return json.loads(path.read_text(encoding="ascii"))


# -- the declared answers ----------------------------------------------------------------------


@pytest.mark.parametrize(("rule", "name", "source", "declared"), BOUNDARY)
def test_each_boundary_vector_gives_the_answer_declared_for_it(
    rule: str, name: str, source: bytes | str, declared: str
) -> None:
    data = as_bytes(source)
    got = answer(data)
    if declared.startswith("!"):
        assert got == {"cause": declared[1:]}, f"{rule}: {name}"
        return
    expected = (data.decode("utf-8") if declared == SAME else declared).encode("ascii")
    assert got["digest"] == hashlib.sha256(expected).hexdigest(), f"{rule}: {name}"
    assert got.get("canonical", expected.decode()) == expected.decode(), f"{rule}: {name}"
    assert witness(data) == expected, f"{rule}: {name}: Python's json differs"


@pytest.mark.parametrize(("name", "source", "kept"), SPEC_HASH)
def test_the_spec_hash_leaves_out_the_top_level_integrity_member_and_nothing_else(
    name: str, source: str, kept: str
) -> None:
    assert answer(source.encode())["spec_hash"] == hashlib.sha256(kept.encode()).hexdigest(), name


@pytest.mark.parametrize("code", CHARS)
def test_each_boundary_character_is_written_as_the_definition_says_in_both_spellings(
    code: int,
) -> None:
    expected = '{"s":"' + written(code) + '"}'
    for make in (raw_spelling, escaped_spelling):
        data = ('{"s":"' + make(code) + '"}').encode("utf-8")
        assert answer(data)["canonical"] == expected, f"U+{code:04X}"
        assert witness(data) == expected.encode("ascii"), f"U+{code:04X}: Python's json differs"


# -- the files are current -----------------------------------------------------------------


def test_the_boundary_vectors_file_is_current() -> None:
    assert _stored("vectors.json") == json.loads(_text(vectors_document())), (
        f"vectors.json is not what the reader gives now; write the vectors: {REGENERATE}"
    )


def test_the_boundary_character_files_are_current() -> None:
    for name, data in char_files().items():
        path = TESTDATA / "chars" / name
        assert path.is_file() and path.read_bytes() == data, f"{name}: {REGENERATE}"


def test_every_character_in_both_spellings_gives_the_block_digests_chars_json_holds() -> None:
    stored = _stored("chars.json")
    assert stored["block_size"] == BLOCK and stored["limits"] == LIMITS
    assert len(stored["blocks"]) == 272
    for row in stored["blocks"]:
        assert block_row(row[0]) == row, f"block {row[0]} (U+{row[0] * BLOCK:04X}): {REGENERATE}"


def test_the_generated_documents_are_current_and_cover_every_reachable_cause() -> None:
    stored = _stored("generated.json")
    assert stored == json.loads(_text(generated_document())), REGENERATE
    causes = {row["cause"] for row in stored["documents"] if "cause" in row}
    # Size is left to the boundary vectors: a document over 256 KiB in every row is waste.
    assert causes == set(c14n.CAUSES[:15]) - {"document-too-large"}


def test_every_accepted_generated_document_is_written_as_python_json_writes_it() -> None:
    for row in _stored("generated.json")["documents"]:
        if "digest" in row:
            assert hashlib.sha256(witness(input_of(row))).hexdigest() == row["digest"]


def test_the_hold_command_holds_the_vectors_and_names_the_first_difference(
    tmp_path: Path,
) -> None:
    """``python -m forge_core.c14n hold``, which CI runs on a second Python with nothing
    installed, on a copy with two blocks of characters (every block is held above)."""
    from forge_core.c14n.__main__ import Differs, hold, main

    for name in ("vectors.json", "generated.json"):
        (tmp_path / name).write_bytes((TESTDATA / name).read_bytes())
    (tmp_path / "chars").mkdir()
    for name, data in char_files().items():
        (tmp_path / "chars" / name).write_bytes(data)
    chars = _stored("chars.json")
    chars["blocks"] = chars["blocks"][:2]
    (tmp_path / "chars.json").write_text(json.dumps(chars), encoding="ascii")
    assert hold(tmp_path) == [
        f"vectors.json: {len(_stored('vectors.json')['vectors'])} rows held",
        f"chars/: {2 * len(CHARS)} files held",
        f"chars.json: 2 blocks of {BLOCK} held, raw and escaped",
        f"generated.json: {ACCEPTED + REFUSED} documents held ({ACCEPTED} accepted, "
        f"{REFUSED} refused, seed {SEED})",
    ]
    assert main(["hold", str(tmp_path)]) == 0
    vectors = _stored("vectors.json")
    vectors["vectors"][2]["cause"] = "not-json"
    (tmp_path / "vectors.json").write_text(json.dumps(vectors), encoding="ascii")
    with pytest.raises(Differs) as differs:
        hold(tmp_path)
    name = vectors["vectors"][2]["name"]
    assert str(differs.value) == (
        f"vectors.json: row {name!r}: expected {{'cause': 'not-json'}}, "
        "given {'cause': 'byte-order-mark'}"
    )
    assert main(["hold", str(tmp_path)]) == 1
    assert main(["check", str(tmp_path)]) == 2


def test_the_c14n_package_imports_nothing_but_the_standard_library_and_itself() -> None:
    """CI runs the hold command with nothing installed: the package may import only the
    standard library and its own modules (``forge_core/__init__.py`` holds a docstring)."""
    import ast

    folder = Path(c14n.__file__).parent
    allowed = set(sys.stdlib_module_names) | {"forge_core"}
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
                if node.module == "forge_core":
                    names = [f"forge_core.{alias.name}" for alias in node.names]
            for name in names:
                assert name.split(".")[0] in allowed, f"{path.name} imports {name}"
                if name.startswith("forge_core"):
                    assert name.startswith("forge_core.c14n"), f"{path.name} imports {name}"


if __name__ == "__main__":
    write()
    sys.stdout.write(f"wrote the vectors under {TESTDATA}\n")
