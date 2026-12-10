"""The rules of ``sha256-c14n-v1`` that are not one vector each (FB-478).

The definition (``forge-core/docs/fxts/sha256-c14n-v1.md``) promises, and these tests hold:

* **Key order** (§4): every ordered pair of distinct one-character ASCII keys, 16,256 of them,
  written in byte order, as Python's own ``json`` module writes them.
* **Which cause** (§3.4): for every two faults that can meet in one text, the one named is
  the first in reading order, or the first in a token's own order; every pair, both ways
  round, as a table.
* **Numbers, a rule on the text** (§4.2): an integer is written as read; a decimal of at most
  15 significant digits in the range is its own digits with trailing zeros trimmed, and is
  what Python's ``json`` module writes for it. Every decimal of 1 and 2 significant digits at
  every place in the range is checked, and 3 with ``FORGE_C14N_DECIMAL_DIGITS=3``; random
  decimals and integers of up to 15 digits beside them (``FORGE_C14N_RANDOM``, 2,000 by
  default).
* **The fixed point**: canonical bytes, read again, give themselves (when they are within
  the size limit).
* **The API**: a file over the limit is refused unread; a value is held to the same rules as a
  file; verifying follows §7, Forge's own verifier and a stricter one.
* **A value is hashed as its document is**: the value of a document the form read is never
  written longer than that document, so the size limit never refuses it; every accepted
  vector, and ten shapes of document at exactly the limit.
* **What is kept**: the readings kept are bounded by the bytes of their documents, a refused
  document is not kept, and the count holds when threads read at once.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import os
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from forge_core import c14n

TESTDATA = Path(__file__).resolve().parents[2] / "src" / "go" / "c14n" / "testdata"
DECIMAL_DIGITS = int(os.getenv("FORGE_C14N_DECIMAL_DIGITS", "2"))
RANDOM = int(os.getenv("FORGE_C14N_RANDOM", "2000"))


def cause(data: bytes | str) -> str | None:
    try:
        c14n.read(data.encode("utf-8") if isinstance(data, str) else data)
    except c14n.Refused as refused:
        return refused.cause
    return None


def canonical(text: str) -> str:
    return c14n.read(text.encode("utf-8")).canonical.decode("ascii")


def python_json(text: str) -> str:
    value = json.loads(text)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# -- key order -------------------------------------------------------------------------------


def test_every_pair_of_one_character_ascii_keys_is_written_in_byte_order() -> None:
    checked = 0
    for first, second in itertools.permutations(range(128), 2):
        text = json.dumps({chr(first): 1, chr(second): 2})
        assert canonical(text) == python_json(text), (first, second)
        checked += 1
    assert checked == 16_256


# -- which cause -------------------------------------------------------------------------------

#: A member that holds exactly one fault of the named cause; ``{n}`` is its own key's number.
#: The duplicate repeats the key ``k`` that every text below begins with.
FAULTS = {
    "not-json": '"m{n}":tru',
    "too-deep": '"m{n}":' + "[" * 32 + "]" * 32,
    "lone-surrogate": '"m{n}":"\\ud800"',
    "key-not-ascii": '"\\u00e9{n}":1',
    "duplicate-key": '"k":{n}',
    "non-number": '"m{n}":NaN',
    "number-has-exponent": '"m{n}":1e5',
    "negative-zero": '"m{n}":-0',
    "integer-too-long": '"m{n}":1234567890123456',
    "decimal-too-long": '"m{n}":1.234567890123456',
    "number-out-of-range": '"m{n}":0.00001',
}


@pytest.mark.parametrize(("first", "second"), list(itertools.permutations(FAULTS, 2)))
def test_of_two_faults_in_one_text_the_first_in_reading_order_is_named(
    first: str, second: str
) -> None:
    text = '{"k":0,' + FAULTS[first].format(n=1) + "," + FAULTS[second].format(n=2) + "}"
    assert cause(text) == first


def test_each_fault_alone_is_named_by_its_own_cause() -> None:
    for name, member in FAULTS.items():
        assert cause('{"k":0,' + member.format(n=1) + "}") == name


BOM = b"\xef\xbb\xbf"
OVER = b'{"a":"' + b"x" * c14n.LIMITS.bytes + b'"}'

#: Faults that meet in one place, where the order is the definition's, not the text's.
SAME_PLACE = [
    ("over the limit, with a byte-order mark", BOM + OVER, "document-too-large"),
    ("over the limit, not UTF-8", OVER[:-2] + b'\xff"}', "document-too-large"),
    ("a byte-order mark, then not UTF-8", BOM + b'{"a":"\xff"}', "byte-order-mark"),
    ("a byte-order mark, then a top level that is an array", BOM + b"[]", "byte-order-mark"),
    ("not UTF-8 after a syntax fault", b'{x "\xff"}', "not-utf8"),
    ("not UTF-8 after NaN", b'{"a":NaN,"b":"\xff"}', "not-utf8"),
    ("an array holding NaN", b"[NaN]", "top-level-not-object"),
    ("an array, never closed", b"[", "top-level-not-object"),
    ("an exponent on a negative zero", b'{"a":-0e0}', "number-has-exponent"),
    ("an exponent on 16 digits", b'{"a":1234567890123456e0}', "number-has-exponent"),
    ("an exponent on a decimal below the range", b'{"a":0.00001e0}', "number-has-exponent"),
    ("a negative zero with 20 zeros", b'{"a":-0.00000000000000000000}', "negative-zero"),
    ("17 significant digits at 10^16", b'{"a":12345678901234567.0}', "decimal-too-long"),
    ("16 significant digits below the range", b'{"a":0.00001234567890123456}', "decimal-too-long"),
    ("a lone surrogate, then non-ASCII, in one key", b'{"\\ud800\\u00e9":1}', "lone-surrogate"),
    ("a non-ASCII key twice", b'{"\\u00e9":1,"\\u00e9":2}', "key-not-ascii"),
    ("a lone surrogate key twice", b'{"\\ud800":1,"\\ud800":2}', "lone-surrogate"),
    ("a key twice, then a raw control character", b'{"a":1,"a":"\x01"}', "duplicate-key"),
    ("a lone surrogate, then a raw control character", b'{"a":"\\ud800\x01"}', "lone-surrogate"),
]


@pytest.mark.parametrize(("name", "data", "named"), SAME_PLACE)
def test_faults_that_meet_in_one_place_are_named_in_the_definitions_order(
    name: str, data: bytes, named: str
) -> None:
    assert cause(data) == named, name


# -- numbers -------------------------------------------------------------------------------


def placements(body: str) -> list[str]:
    """Every place the point can sit for these significant digits, inside the range."""
    texts = []
    for point in range(-3, 17):
        if point <= 0:
            texts.append("0." + "0" * -point + body)
        elif point >= len(body):
            texts.append(body + "0" * (point - len(body)) + ".0")
        else:
            texts.append(body[:point] + "." + body[point:])
    return texts


def trimmed(text: str) -> str:
    sign = "-" if text.startswith("-") else ""
    whole, _, fraction = text.lstrip("-").partition(".")
    return f"{sign}{whole}.{fraction.rstrip('0') or '0'}"


def test_every_short_decimal_at_every_place_is_its_own_digits_trimmed() -> None:
    checked = 0
    for digits in range(1, DECIMAL_DIGITS + 1):
        for number in range(10 ** (digits - 1), 10**digits):
            body = str(number)
            if body.endswith("0"):
                continue
            for text in placements(body):
                for sign, zeros in itertools.product(("", "-"), ("", "0", "00")):
                    literal = sign + text + zeros
                    document = '{"a":' + literal + "}"
                    assert canonical(document) == '{"a":' + trimmed(literal) + "}", literal
                    assert canonical(document) == python_json(document), literal
                    checked += 1
    assert checked >= 5_400


def test_random_decimals_and_integers_of_up_to_15_digits_follow_the_text_rule() -> None:
    rng = random.Random(478)
    for _ in range(RANDOM):
        body = str(rng.randrange(1, 10)) + "".join(
            str(rng.randrange(10)) for _ in range(rng.randrange(0, 14))
        )
        body = body.rstrip("0") or "1"
        sign = "-" if rng.random() < 0.3 else ""
        decimal = sign + rng.choice(placements(body))
        document = '{"a":' + decimal + "}"
        assert canonical(document) == '{"a":' + trimmed(decimal) + "}" == python_json(document)
        integer = sign + body[: rng.randrange(1, 16)]
        assert canonical('{"a":' + integer + "}") == '{"a":' + integer + "}"


def test_sixteen_significant_digits_are_refused_where_a_double_would_change_them() -> None:
    assert cause('{"a":9007199254740993.0}') == "decimal-too-long"
    assert python_json('{"a":9007199254740993.0}') == '{"a":9007199254740992.0}'


# -- the fixed point ---------------------------------------------------------------------------


def accepted_inputs() -> list[bytes]:
    found = []
    for name in ("vectors.json", "generated.json"):
        document = json.loads((TESTDATA / name).read_text(encoding="ascii"))
        rows = document.get("vectors") or document.get("documents")
        found += [input_of(row) for row in rows if "digest" in row]
    return found


def input_of(row: dict) -> bytes:
    """A row's input: its bytes, or a long run written as its parts (the documents at the
    size limit are written so)."""
    if "input" in row:
        return base64.b64decode(row["input"])
    head, run, count, tail = row["input_parts"]
    return base64.b64decode(head) + bytes([run]) * count + base64.b64decode(tail)


def test_canonical_bytes_read_again_give_themselves() -> None:
    inputs = accepted_inputs()
    assert len(inputs) > 500
    for data in inputs:
        first = c14n.read(data).canonical
        if len(first) <= c14n.LIMITS.bytes:
            assert c14n.read(first).canonical == first


def test_a_value_the_form_read_gives_the_same_bytes_when_written_again() -> None:
    """So a value carried from a strict reading may be hashed again from the value: what
    :func:`c14n.of_value` writes and reads back is the document it came from."""
    for data in accepted_inputs():
        document = c14n.read(data)
        assert len(c14n._written(document.value)) <= len(data)
        again = c14n.of_value(document.value)
        assert (again.canonical, again.spec_hash) == (document.canonical, document.spec_hash)


def filled(unit: str) -> bytes:
    """A document of exactly the size limit, with no white space: one unit repeated in a
    list, and a string that takes up what is left."""
    limit = c14n.LIMITS.bytes
    head, middle, tail = '{"v":[', '],"p":"', '"}'
    room = limit - len(head) - len(middle) - len(tail)
    size = len(unit.encode("utf-8"))
    count = (room + 1) // (size + 1)
    body = ",".join([unit] * count)
    padding = "x" * (room - len(body.encode("utf-8")))
    data = (head + body + middle + padding + tail).encode("utf-8")
    assert len(data) == limit
    return data


def keyed() -> bytes:
    """A document of exactly the size limit that is one object of many keys."""
    limit = c14n.LIMITS.bytes
    members = []
    used = len('{"p":""}')
    number = 0
    while used + len(member := f'"k{number:06d}":0,') <= limit:
        members.append(member)
        used += len(member)
        number += 1
    data = ("{" + "".join(members) + '"p":"' + "x" * (limit - used) + '"}').encode("ascii")
    assert len(data) == limit
    return data


AT_THE_LIMIT = {
    "small integers": lambda: filled("0"),
    "empty lists": lambda: filled("[]"),
    "many keys": keyed,
    "a short escape": lambda: filled('"\\n"'),
    "a control character": lambda: filled('"\\u000b"'),
    "an escaped solidus": lambda: filled('"\\/"'),
    "a character written as an escape": lambda: filled('"\\u00e9"'),
    "a character written as it is": lambda: filled('"\u00e9"'),
    "a surrogate pair": lambda: filled('"\\ud83d\\ude00"'),
    "decimals with a trailing zero": lambda: filled("1.50"),
}


@pytest.mark.parametrize("shape", sorted(AT_THE_LIMIT))
def test_the_value_of_a_document_at_the_size_limit_is_hashed_as_the_document_is(
    shape: str,
) -> None:
    """A document the form read is never refused when its value is hashed: written again
    it is not longer, so it is within the limit it was read under. Found by the blast-radius
    check of FB-478: written with spaces, a schema of 200 KB that the hub's registry had
    read was refused when it was hashed."""
    data = AT_THE_LIMIT[shape]()
    document = c14n.read(data)
    assert len(c14n._written(document.value)) <= len(data)
    again = c14n.of_value(document.value)
    assert (again.canonical, again.spec_hash) == (document.canonical, document.spec_hash)


# -- the API -----------------------------------------------------------------------------------


def test_a_file_over_the_limit_is_refused_before_it_is_read(tmp_path: Path) -> None:
    path = tmp_path / "big.json"
    path.write_bytes(b"{" + b" " * c14n.LIMITS.bytes + b"}")
    with pytest.raises(c14n.Refused) as refused:
        c14n.read_path(path)
    assert (refused.value.cause, refused.value.offset) == ("document-too-large", 0)


def test_a_file_within_the_limit_reads_as_its_bytes_do(tmp_path: Path) -> None:
    path = tmp_path / "small.json"
    path.write_bytes(b'{ "b": 1.50, "a": [true] }\n')
    assert c14n.read_path(path) == c14n.read(path.read_bytes())
    assert c14n.read_path(path).canonical == b'{"a":[true],"b":1.5}'


def test_a_value_is_held_to_the_rules_a_file_is() -> None:
    assert c14n.of_value({"b": 2, "a": [1.5, None]}).canonical == b'{"a":[1.5,null],"b":2}'
    for value, named in (
        ({"a": 0.1 + 0.2}, "decimal-too-long"),
        ({"a": 1e-05}, "number-has-exponent"),
        ({"a": float("inf")}, "non-number"),
        ({"a": -0.0}, "negative-zero"),
        ({"a": 10**15}, "integer-too-long"),
        ({"\u00e9": 1}, "key-not-ascii"),
        ([1], "top-level-not-object"),
    ):
        with pytest.raises(c14n.Refused) as refused:
            c14n.of_value(value)
        assert refused.value.cause == named, value
    with pytest.raises(TypeError):
        c14n.of_value({"a": {1: "a key that is not a string"}})


def test_a_documents_value_is_plain_python_with_decimals_as_floats() -> None:
    document = c14n.read(b'{"a":[1,1.50,"x",true,null,{"b":-2}]}')
    assert document.value == {"a": [1, 1.5, "x", True, None, {"b": -2}]}
    assert type(document.value["a"][0]) is int and type(document.value["a"][1]) is float


def stamped(method: object = "sha256-c14n-v1", recorded: object = None) -> c14n.Document:
    body = {"a": 1}
    spec_hash = c14n.of_value(body).digest if recorded is None else recorded
    integrity: dict[str, object] = {"spec_hash": spec_hash}
    if method is not None:
        integrity["hash_method"] = method
    return c14n.of_value({**body, "integrity": integrity})


@pytest.mark.parametrize(
    ("document", "strict", "verdict"),
    [
        (c14n.of_value({"a": 1}), False, (None, None)),
        (c14n.of_value({"a": 1, "integrity": {"hash_method": "x"}}), True, (None, None)),
        (c14n.of_value({"a": 1, "integrity": "x"}), False, (False, "integrity-not-object")),
        (stamped(), False, (True, None)),
        (stamped(), True, (True, None)),
        (stamped("sha256-jcs"), False, (True, None)),
        (stamped("sha256-jcs"), True, (False, "hash-method-unknown")),
        (stamped(None), False, (True, None)),
        (stamped(None), True, (False, "hash-method-missing")),
        (stamped("md5"), False, (False, "hash-method-unknown")),
        (stamped(["a list"]), False, (False, "hash-method-unknown")),
        (stamped(recorded="A" * 64), False, (False, "spec-hash-malformed")),
        (stamped(recorded="a" * 63), False, (False, "spec-hash-malformed")),
        (stamped(recorded="a" * 64), False, (False, None)),
    ],
)
def test_verifying_follows_the_definitions_section_7(
    document: c14n.Document, strict: bool, verdict: tuple[bool | None, str | None]
) -> None:
    found = c14n.verify(document, strict=strict)
    assert (found.verified, found.cause) == verdict
    assert found.cause is None or found.cause in c14n.CAUSES


def test_a_value_nested_deeper_than_the_limit_is_refused_before_it_is_written() -> None:
    """A value is written as JSON text by a writer that recurses, so one nested far past the
    limit is refused by its cause before that writer is asked, not by the interpreter."""
    deep: list = []
    for _ in range(100_000):
        deep = [deep]
    with pytest.raises(c14n.Refused) as refused:
        c14n.of_value({"a": deep})
    assert refused.value.cause == "too-deep"
    inside: dict = {}
    for _ in range(c14n.LIMITS.depth - 1):
        inside = {"a": inside}
    assert c14n.of_value(inside).canonical.count(b"{") == c14n.LIMITS.depth


def test_without_a_member_is_what_the_spec_hash_takes() -> None:
    """Leaving out a top-level member, as the spec hash does for ``integrity`` and a signed
    manifest for ``signatures`` (``forge-approval-v1.md`` §5.2; FB-485)."""
    inputs = accepted_inputs()
    for data in inputs:
        document = c14n.read(data)
        assert hashlib.sha256(document.without("integrity")).hexdigest() == document.spec_hash
        assert document.without("not a member") == document.canonical
    document = c14n.read(b'{"b": 1, "signatures": ["x"], "a": 2}')
    assert document.without("signatures") == b'{"a":2,"b":1}'


def test_the_same_bytes_are_read_once_and_each_document_has_its_own_value() -> None:
    """Reading is a pure function of the bytes, so a reading is kept. What is kept cannot be
    changed through a document: each has its own value."""
    data = b'{"b": [1, 2], "a": {"c": 1.50}}'
    first, second = c14n.read(data), c14n.read(data)
    assert first == second and first.value is not second.value
    first.value["b"].append(3)
    first.value["a"]["c"] = 9
    assert second.value == {"b": [1, 2], "a": {"c": 1.5}}
    assert c14n.read(data).value == {"b": [1, 2], "a": {"c": 1.5}}
    assert c14n.read(data).canonical == b'{"a":{"c":1.5},"b":[1,2]}'


def numbered(number: int, size: int) -> bytes:
    return b'{"n":%d,"p":"' % number + b"x" * size + b'"}'


def test_what_is_kept_is_bounded_by_the_bytes_of_its_documents() -> None:
    """A hub is sent documents by others (a schema to register), and a reading can take tens
    of times its document's bytes, so what the reader keeps is bounded by bytes, not by a
    count. Found by the blast-radius check of FB-478."""
    kept = c14n._kept
    assert kept.limit >= c14n.LIMITS.bytes  # so the newest reading always stays
    for number in range(40):  # 4 MB of documents that differ: twice the bound
        c14n.read(numbered(number, 100_000))
        assert sum(map(len, kept.documents())) == kept.bytes <= kept.limit
    newest = numbered(39, 100_000)
    assert kept.documents()[-1] == newest
    assert numbered(0, 100_000) not in kept.documents()  # the oldest went
    assert c14n.read(newest)._read is c14n.read(newest)._read  # and it is read once


def test_a_refused_document_is_not_kept() -> None:
    data = b'{"a":1,"a":2,"p":"' + b"x" * 1000 + b'"}'
    with pytest.raises(c14n.Refused, match="duplicate-key"):
        c14n.read(data)
    assert data not in c14n._kept.documents()


def test_the_count_of_what_is_kept_holds_when_threads_read_at_once() -> None:
    documents = [numbered(number, 50_000) for number in range(60)]  # 3 MB: more than is kept
    digests = {data: c14n.read(data).digest for data in documents}

    def read_all(seed: int) -> bool:
        order = documents[:]
        random.Random(seed).shuffle(order)
        return all(c14n.read(data).digest == digests[data] for data in order)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(read_all, range(8)))
    kept = c14n._kept
    assert sum(map(len, kept.documents())) == kept.bytes <= kept.limit
