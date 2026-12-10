"""Forge's one reader of JSON for hashing, and the one writer of the bytes it hashes.

``sha256-c14n-v1`` is defined in ``forge-core/docs/fxts/sha256-c14n-v1.md``: a function from
bytes to either canonical bytes and their SHA-256, or one refusal cause from the governed list
``c14n-refusals``. Every Forge path that takes a hash over JSON goes through here (the
admission record's §13, law 5): a spec or a governed list (:attr:`Document.spec_hash`), a
schema version, an object schema, the trust anchor's pin, a schema the hub registers
(:attr:`Document.digest`), and a model whose dump is hashed (:func:`of_value`): an accepted
gap, the shift calendar.

A :class:`Document` is read once and owns its bytes: callers never choose separators, never
leave out the integrity block themselves and never meet a number's spelling. The reading
itself is in :mod:`forge_core.c14n.reader`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from threading import Lock
from typing import Any, NamedTuple

from forge_core.c14n.reader import (
    ARRAY,
    DECIMAL,
    INTEGER,
    MAX_BYTES,
    MAX_DEPTH,
    MAX_INTEGER_DIGITS,
    MAX_SIGNIFICANT_DIGITS,
    OBJECT,
    READING_CAUSES,
    STRING,
    VERIFYING_CAUSES,
    Node,
    Refused,
    read_tree,
    without_member,
    write,
)

__all__ = [
    "CAUSES",
    "HASH_METHOD",
    "LIMITS",
    "Document",
    "Limits",
    "Refused",
    "Verdict",
    "of_value",
    "read",
    "read_path",
    "verify",
]

#: Every cause of the governed list ``c14n-refusals``, in its order: reading, then verifying.
CAUSES: tuple[str, ...] = READING_CAUSES + VERIFYING_CAUSES

#: The one method this form is, and the label three released schemas still allow for it.
HASH_METHOD = "sha256-c14n-v1"
_FORGE_LABELS = frozenset({HASH_METHOD, "sha256-jcs"})
_HASH = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Limits:
    """The limits of the definition's §2. A decimal is also held to the range 0, or a
    magnitude from 0.0001 up to 10^16, which is not a number to tune."""

    bytes: int
    depth: int
    integer_digits: int
    significant_digits: int


LIMITS = Limits(MAX_BYTES, MAX_DEPTH, MAX_INTEGER_DIGITS, MAX_SIGNIFICANT_DIGITS)


class _Read:
    """What one reading of one text gave: its tree, and the bytes and digests written from
    it when they are first asked for. It holds nothing a caller can change, so one reading
    serves every later reading of the same bytes."""

    def __init__(self, tree: Node) -> None:
        self.tree = tree

    @cached_property
    def canonical(self) -> bytes:
        return write(self.tree)

    @cached_property
    def digest(self) -> str:
        return hashlib.sha256(self.canonical).hexdigest()

    @cached_property
    def spec_hash(self) -> str:
        return hashlib.sha256(write(without_member(self.tree, "integrity"))).hexdigest()


class Document:
    """A document as the form read it.

    ``value`` is the document as plain Python values, for whoever uses it; a decimal is a
    float made from its text. Each document has its own, so changing it changes nothing
    else: ``canonical``, ``digest`` and ``spec_hash`` are written from what was read.
    """

    __slots__ = ("_read", "_value")

    def __init__(self, reading: _Read) -> None:
        self._read = reading
        self._value: Any = _NOT_BUILT

    @property
    def value(self) -> Any:
        if self._value is _NOT_BUILT:
            self._value = _value(self._read.tree)
        return self._value

    @property
    def canonical(self) -> bytes:
        return self._read.canonical

    @property
    def digest(self) -> str:
        return self._read.digest

    @property
    def spec_hash(self) -> str:
        return self._read.spec_hash

    def without(self, name: str) -> bytes:
        """The canonical bytes with the top-level member ``name`` left out, whatever its value:
        what the spec hash takes for ``integrity`` (§6), and a signed manifest for its
        ``signatures`` (``forge-approval-v1.md`` §5.2)."""
        return write(without_member(self._read.tree, name))

    def __eq__(self, other: object) -> bool:
        """Two documents are the same document when the form writes them the same."""
        if not isinstance(other, Document):
            return NotImplemented
        return self.canonical == other.canonical

    __hash__ = None  # type: ignore[assignment]  # its value can be changed by whoever holds it

    def __repr__(self) -> str:
        return f"Document(digest={self.digest[:16]}…, {len(self.canonical)} canonical bytes)"


_NOT_BUILT: Any = object()
#: How many bytes of documents are kept as readings. Reading is a pure function of the bytes,
#: so the same bytes are read once: a gate run reads each governed document several times,
#: and a spec's hash is verified each time a runner meets it. One run of the gate asks for
#: 278 documents of 1.6 MB together (measured 2026-12-09), so two mebibytes hold a whole run.
#: The bound is on bytes and not on a count because a reading takes up to 44 times its
#: document's bytes (a document of empty lists, measured): a count of 256 let a hub that was
#: sent large documents hold 3 GB; under this bound the eight such documents that fit hold
#: 94 MB (measured), and that is the very worst.
KEPT_BYTES = 2 * 1024 * 1024


class _Kept:
    """The readings kept, the newest last, bounded by the bytes of their documents.

    A hub reads from more than one thread, so every step is taken under one lock. Reading
    itself is done outside it: two threads that meet the same new bytes both read them, and
    the first reading kept is the one both are given.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.bytes = 0
        self._readings: OrderedDict[bytes, _Read] = OrderedDict()
        self._lock = Lock()

    def __len__(self) -> int:
        return len(self._readings)

    def documents(self) -> list[bytes]:
        with self._lock:
            return list(self._readings)

    def get(self, data: bytes) -> _Read | None:
        with self._lock:
            found = self._readings.get(data)
            if found is not None:
                self._readings.move_to_end(data)
            return found

    def keep(self, data: bytes, reading: _Read) -> _Read:
        """Keep a reading and give the one kept for these bytes. The oldest readings go when
        the documents kept pass the bound; the bound is not below one document's limit, so
        the newest always stays."""
        with self._lock:
            found = self._readings.setdefault(data, reading)
            if found is reading:
                self.bytes += len(data)
                while self.bytes > self.limit:
                    dropped, _ = self._readings.popitem(last=False)
                    self.bytes -= len(dropped)
            return found


_kept = _Kept(max(KEPT_BYTES, MAX_BYTES))


def _reading(data: bytes) -> _Read:
    """The reading of these bytes: the one kept, or a new one, which is then kept. A refused
    document is never kept."""
    found = _kept.get(data)
    return found if found is not None else _kept.keep(data, _Read(read_tree(data)))


class Verdict(NamedTuple):
    """What verifying a document's recorded hash found (§7).

    ``verified`` is True when the recorded hash is the spec hash, False when it is not or
    when a verifying cause refuses it, and None when the document is not hashed (no
    integrity block, or none with a ``spec_hash``): it is stamped, not refused.
    """

    verified: bool | None
    cause: str | None
    message: str


def read(data: bytes) -> Document:
    """The document these bytes are, or :class:`Refused` with its one cause."""
    return Document(_reading(bytes(data)))


def read_path(path: str | Path) -> Document:
    """The document in a file. A file larger than the limit is refused before it is read."""
    file = Path(path)
    if file.stat().st_size > MAX_BYTES:
        raise Refused("document-too-large", 0)
    return read(file.read_bytes())


def of_value(value: Any) -> Document:
    """The document a JSON-shaped value is: written as JSON text, then read like any other.

    For what is hashed from a model rather than a file (an accepted gap, the shift
    calendar). The value passes the same rules and is refused with the same causes as a
    file: a float the writer would spell with an exponent or seventeen digits, a non-ASCII
    key. A key that is not a string is refused here, by :class:`TypeError`, rather than
    turned into one on the way.

    The value of a document the form read is never refused here: see :func:`_written`.
    """
    return read(_written(value))


def _written(value: Any) -> bytes:
    """A JSON-shaped value as JSON text, with no white space.

    No white space, so that the value of a document the form read is never written longer
    than that document was: every token is written as it was read or shorter (a ``\\u``
    escape becomes its character, trailing zeros of a decimal go), and the white space goes.
    The size limit therefore cannot refuse a value whose document it accepted.
    """
    pending = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, dict):
            if not all(isinstance(key, str) for key in item):
                msg = "a key that is not a string has no JSON form; it is not converted"
                raise TypeError(msg)
            inner = item.values()
        elif isinstance(item, list | tuple):
            inner = item
        else:
            continue
        if depth > MAX_DEPTH:  # before the text is written: the writer of JSON text recurses
            raise Refused("too-deep", 0)
        pending.extend((child, depth + 1) for child in inner)
    text = json.dumps(value, ensure_ascii=False, allow_nan=True, separators=(",", ":"))
    return text.encode("utf-8")


def verify(document: Document, *, strict: bool = False) -> Verdict:
    """Whether the document's recorded spec hash is its spec hash (§7).

    Forge's own verifier (``strict=False``) runs this form for the label ``sha256-jcs`` too
    and takes a missing method as this one, while its released schemas allow both. A
    stricter verifier refuses those with ``hash-method-unknown`` and ``hash-method-missing``,
    as Forge will once the approvals record's "one name" is built.
    """
    if not isinstance(document.value, dict) or "integrity" not in document.value:
        return Verdict(None, None, "not hashed: no integrity block")
    integrity = document.value["integrity"]
    if not isinstance(integrity, dict):
        return Verdict(False, "integrity-not-object", "the integrity block is not an object")
    if "spec_hash" not in integrity:
        return Verdict(None, None, "not hashed: the integrity block has no spec_hash")
    method = integrity.get("hash_method")
    if method is None and strict:
        return Verdict(False, "hash-method-missing", "the integrity block names no hash method")
    run = {HASH_METHOD} if strict else _FORGE_LABELS
    if method is not None and (not isinstance(method, str) or method not in run):
        return Verdict(False, "hash-method-unknown", f"the hash method {method!r} is not run")
    recorded = integrity["spec_hash"]
    if not isinstance(recorded, str) or not _HASH.fullmatch(recorded):
        return Verdict(False, "spec-hash-malformed", "the recorded hash is not 64 lower-case hex")
    if recorded != document.spec_hash:
        return Verdict(
            False,
            None,
            f"the content was changed since it was hashed: recorded {recorded[:16]}…, "
            f"now {document.spec_hash[:16]}…",
        )
    return Verdict(True, None, "the recorded hash is the spec hash")


def _value(tree: Node) -> Any:
    """Plain Python values for a tree, built with a stack of its own like the tree was."""
    kind, body = tree
    if kind not in (OBJECT, ARRAY):
        return _scalar(kind, body)
    root: Any = {} if kind == OBJECT else []
    pending: list[tuple[Node, Any]] = [(tree, root)]
    while pending:
        (kind, body), target = pending.pop()
        children = body if kind == ARRAY else [child for _, child in body]
        for index, (child_kind, child_body) in enumerate(children):
            if child_kind in (OBJECT, ARRAY):
                made: Any = {} if child_kind == OBJECT else []
                pending.append(((child_kind, child_body), made))
            else:
                made = _scalar(child_kind, child_body)
            if kind == ARRAY:
                target.append(made)
            else:
                target[body[index][0]] = made
    return root


def _scalar(kind: int, text: str) -> Any:
    if kind == STRING:
        return text
    if kind == INTEGER:
        return int(text)
    if kind == DECIMAL:
        return float(text)
    return {"true": True, "false": False, "null": None}[text]
