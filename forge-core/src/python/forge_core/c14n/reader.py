"""The reader and the writer of ``sha256-c14n-v1`` (``forge-core/docs/fxts/sha256-c14n-v1.md``).

Every hash Forge takes over JSON is taken over the bytes this module writes, and only over a
document this module has read (the admission record's §13, law 5). The reader reads the text
once, from left to right, and stops at the first fault with one cause from the governed list
``c14n-refusals``; when a text holds several faults, the one it names is the one the
definition's §3.4 names, so a reader in any language names the same. The writer writes the
tree the reader built, so it never meets a value the reader has not checked.

Three things are absent on purpose, and a test keeps them out:

- the ``json`` module: its callbacks would name a different cause, and its behaviour is the
  interpreter's;
- floating point: a number keeps the text it was written in, and a decimal's canonical form
  is a rule on that text (§4.2);
- recursion: containers are read and written with a stack of their own, so the nesting
  limit decides how deep a document may be, not the interpreter.

A tree is made of tuples whose first item says what they are: ``(OBJECT, [(key, node), ...])``
in the order read, ``(ARRAY, [node, ...])``, ``(STRING, text)``, ``(INTEGER, text)``,
``(DECIMAL, canonical text)`` and ``(LITERAL, "true" | "false" | "null")``.
"""

from __future__ import annotations

import re
from typing import Any

#: The limits of §2.
MAX_BYTES = 262_144
MAX_DEPTH = 32
MAX_INTEGER_DIGITS = 15
MAX_SIGNIFICANT_DIGITS = 15

#: The reading causes of §3.3, in the order of the governed list.
READING_CAUSES = (
    "document-too-large",
    "byte-order-mark",
    "not-utf8",
    "not-json",
    "top-level-not-object",
    "too-deep",
    "lone-surrogate",
    "key-not-ascii",
    "duplicate-key",
    "non-number",
    "number-has-exponent",
    "negative-zero",
    "integer-too-long",
    "decimal-too-long",
    "number-out-of-range",
)
#: The verifying causes of §7, in the order of the governed list.
VERIFYING_CAUSES = (
    "integrity-not-object",
    "hash-method-missing",
    "hash-method-unknown",
    "spec-hash-malformed",
)

OBJECT, ARRAY, STRING, INTEGER, DECIMAL, LITERAL = range(6)

Node = tuple[int, Any]

_BOM = b"\xef\xbb\xbf"
_WHITE = re.compile(r"[ \t\n\r]*")
_PLAIN = re.compile(r'[^"\\\x00-\x1f]*')
_DIGITS = re.compile(r"[0-9]*")
_HEX = frozenset("0123456789abcdefABCDEF")
_SHORT = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_LITERALS = ("true", "false", "null")
_NON_NUMBERS = ("NaN", "Infinity", "-Infinity")

#: How §4.1 writes the ASCII characters that are not written as themselves.
_ASCII_ESCAPES = {
    **{code: f"\\u{code:04x}" for code in range(0x20)},
    0x08: "\\b",
    0x09: "\\t",
    0x0A: "\\n",
    0x0C: "\\f",
    0x0D: "\\r",
    0x22: '\\"',
    0x5C: "\\\\",
    0x7F: "\\u007f",
}


class Refused(ValueError):  # noqa: N818  (it names the form's answer, as the causes do)
    """A document the form does not read: one cause from the governed list, and the byte
    offset of its place in the text (§3.4); 0 for a cause found before parsing, the first
    byte that is not UTF-8 for ``not-utf8``."""

    def __init__(self, cause: str, offset: int) -> None:
        if cause not in READING_CAUSES:
            msg = f"{cause!r} is not a reading cause of c14n-refusals"
            raise ValueError(msg)
        self.cause = cause
        self.offset = offset
        super().__init__(f"{cause} at byte {offset}")


def read_tree(data: bytes) -> Node:
    """The tree of a document, or :class:`Refused` with the one cause §3.4 names."""
    if len(data) > MAX_BYTES:
        raise Refused("document-too-large", 0)
    if data.startswith(_BOM):
        raise Refused("byte-order-mark", 0)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Refused("not-utf8", exc.start) from None
    return _Text(text).document()


def write(node: Node) -> bytes:
    """The canonical bytes of a tree (§4): no white space, keys in byte order, ASCII only."""
    out: list[str] = []
    pending: list[Node | str] = [node]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            out.append(item)
            continue
        kind, body = item
        if kind == OBJECT:
            parts: list[Node | str] = ["{"]
            for index, (key, child) in enumerate(sorted(body, key=_key)):
                parts += ["," if index else "", f'"{escape(key)}":', child]
            parts.append("}")
            pending.extend(reversed(parts))
        elif kind == ARRAY:
            parts = ["["]
            for index, child in enumerate(body):
                parts += ["," if index else "", child]
            parts.append("]")
            pending.extend(reversed(parts))
        elif kind == STRING:
            out.append(f'"{escape(body)}"')
        else:  # INTEGER, DECIMAL and LITERAL keep their canonical text
            out.append(body)
    return "".join(out).encode("ascii")


def without_member(node: Node, name: str) -> Node:
    """A top-level object with its member ``name`` left out, whatever its value (§6)."""
    kind, members = node
    return (kind, [member for member in members if member[0] != name])


def escape(text: str) -> str:
    """A string's characters as §4.1 writes them, without the quotes."""
    written = text.translate(_ASCII_ESCAPES)
    if written.isascii():
        return written
    return "".join(char if char < "\x80" else _wide(ord(char)) for char in written)


def _wide(code: int) -> str:
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    code -= 0x10000
    return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"


def _key(member: tuple[str, Node]) -> str:
    return member[0]  # keys are ASCII: code point order is byte order


class _Text:
    """One reading of one decoded text, left to right."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.end = len(text)
        self.at = 0

    def refuse(self, cause: str, at: int | None = None) -> Refused:
        place = self.at if at is None else at
        return Refused(cause, len(self.text[:place].encode("utf-8")))

    def skip_white(self) -> None:
        self.at = _WHITE.match(self.text, self.at).end()

    def document(self) -> Node:
        self.skip_white()
        if self.at >= self.end:
            raise self.refuse("not-json")
        if self.text[self.at] != "{":
            raise self.refuse("top-level-not-object")
        tree = self.value()
        self.skip_white()
        if self.at != self.end:
            raise self.refuse("not-json")
        return tree

    def value(self) -> Node:
        """The value that starts here, containers included, read with a stack of frames:
        ``[kind, children, keys seen, the key whose value is due]``."""
        frames: list[list[Any]] = []
        while True:
            self.skip_white()
            if self.at >= self.end:
                raise self.refuse("not-json")
            char = self.text[self.at]
            if char in "{[":
                if len(frames) >= MAX_DEPTH:
                    raise self.refuse("too-deep")
                self.at += 1
                frame = [OBJECT if char == "{" else ARRAY, [], set(), None]
                frames.append(frame)
                self.skip_white()
                if self.at < self.end and self.text[self.at] == ("}" if char == "{" else "]"):
                    self.at += 1
                    node: Node = (frame[0], frame[1])
                    frames.pop()
                else:
                    if frame[0] == OBJECT:
                        self.key(frame)
                    continue
            else:
                node = self.scalar()
            while True:  # place the value, then read what follows it
                if not frames:
                    return node
                frame = frames[-1]
                frame[1].append(node if frame[0] == ARRAY else (frame[3], node))
                self.skip_white()
                if self.at >= self.end:
                    raise self.refuse("not-json")
                char = self.text[self.at]
                if char == ",":
                    self.at += 1
                    if frame[0] == OBJECT:
                        self.key(frame)
                    break
                if char == ("}" if frame[0] == OBJECT else "]"):
                    self.at += 1
                    node = (frame[0], frame[1])
                    frames.pop()
                    continue
                raise self.refuse("not-json")

    def key(self, frame: list[Any]) -> None:
        self.skip_white()
        if self.at >= self.end or self.text[self.at] != '"':
            raise self.refuse("not-json")
        place = self.at
        name = self.string()
        if not name.isascii():
            raise self.refuse("key-not-ascii", place)
        if name in frame[2]:
            raise self.refuse("duplicate-key", place)
        frame[2].add(name)
        frame[3] = name
        self.skip_white()
        if self.at >= self.end or self.text[self.at] != ":":
            raise self.refuse("not-json")
        self.at += 1

    def string(self) -> str:
        """The string whose opening quote is here, unescaped."""
        text, end = self.text, self.end
        self.at += 1
        parts: list[str] = []
        while True:
            run = _PLAIN.match(text, self.at)
            parts.append(run.group())
            self.at = run.end()
            if self.at >= end:
                raise self.refuse("not-json")
            char = text[self.at]
            if char == '"':
                self.at += 1
                return "".join(parts)
            if char != "\\":  # a raw character below U+0020
                raise self.refuse("not-json")
            place = self.at
            if self.at + 1 >= end:
                raise self.refuse("not-json")
            letter = text[self.at + 1]
            if letter in _SHORT:
                parts.append(_SHORT[letter])
                self.at += 2
                continue
            code = self.hex4(self.at + 2) if letter == "u" else None
            if code is None:
                raise self.refuse("not-json")
            self.at += 6
            if 0xDC00 <= code <= 0xDFFF:
                raise self.refuse("lone-surrogate", place)
            if 0xD800 <= code <= 0xDBFF:
                low = self.hex4(self.at + 2) if text.startswith("\\u", self.at) else None
                if low is None or not 0xDC00 <= low <= 0xDFFF:
                    raise self.refuse("lone-surrogate", place)
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
                self.at += 6
            parts.append(chr(code))

    def hex4(self, start: int) -> int | None:
        digits = self.text[start : start + 4]
        if len(digits) != 4 or not _HEX.issuperset(digits):
            return None
        return int(digits, 16)

    def scalar(self) -> Node:
        text, at = self.text, self.at
        char = text[at]
        if char == '"':
            return (STRING, self.string())
        for word in _LITERALS:
            if text.startswith(word, at):
                self.at += len(word)
                return (LITERAL, word)
        for word in _NON_NUMBERS:
            if text.startswith(word, at):
                raise self.refuse("non-number")
        if char == "-" or "0" <= char <= "9":
            return self.number()
        raise self.refuse("not-json")

    def number(self) -> Node:
        """The number that starts here, checked in §3.4's order for one number."""
        text, start = self.text, self.at
        negative = text[start] == "-"
        at = start + negative
        if text.startswith("0", at):
            at += 1
        elif at < self.end and "1" <= text[at] <= "9":
            at = _DIGITS.match(text, at + 1).end()
        else:
            self.at = at
            raise self.refuse("not-json")
        whole = text[start + negative : at]
        fraction = None
        if text.startswith(".", at):
            end = _DIGITS.match(text, at + 1).end()
            if end == at + 1:
                self.at = end
                raise self.refuse("not-json")
            fraction = text[at + 1 : end]
            at = end
        exponent = False
        if at < self.end and text[at] in "eE":
            at += 1
            if at < self.end and text[at] in "+-":
                at += 1
            end = _DIGITS.match(text, at).end()
            if end == at:
                self.at = end
                raise self.refuse("not-json")
            at, exponent = end, True
        self.at = at
        if exponent:
            raise self.refuse("number-has-exponent", start)
        digits = whole + (fraction or "")
        if negative and not digits.strip("0"):
            raise self.refuse("negative-zero", start)
        if fraction is None:
            if len(whole) > MAX_INTEGER_DIGITS:
                raise self.refuse("integer-too-long", start)
            return (INTEGER, text[start:at])
        significant = digits.strip("0")
        if len(significant) > MAX_SIGNIFICANT_DIGITS:
            raise self.refuse("decimal-too-long", start)
        too_large = len(whole) > 16  # 10^16 or more: the whole part has no leading zero
        too_small = whole == "0" and fraction.startswith("0000")  # below 0.0001
        if significant and (too_large or too_small):
            raise self.refuse("number-out-of-range", start)
        sign = "-" if negative else ""
        return (DECIMAL, f"{sign}{whole}.{fraction.rstrip('0') or '0'}")
