"""The vectors of ``forge-approval/1`` and the test signer that makes them (FB-485).

``forge-core/docs/fxts/forge-approval-v1.md`` §9: a test signer makes security-key signatures
as an authenticator does (SHA-256 of the application, the flags, the counter, SHA-256 of the
signed data), deterministically: Ed25519, and ECDSA by RFC 6979. Every vector carries the
answer it must give, a cause of ``approval-refusals`` or what counts. Python writes the file;
Python and Go read it (``forge-core/src/go/approval/testdata/vectors.json``), and OpenSSH's
``ssh-keygen -Y verify`` checks every signature that counts.

Run ``uv run python tests/approval_vectors.py`` to write the file again, only when the
generator was changed on purpose; a test fails when the file is not what this writes.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
)

from forge_core import c14n
from forge_core.trust import fido

REPO = Path(__file__).resolve().parents[1]
VECTORS = REPO / "forge-core/src/go/approval/testdata/vectors.json"
DEPLOYMENT = "test-deployment"
APPLICATION = b"ssh:forge-" + DEPLOYMENT.encode()
N = fido.P256_ORDER
#: The group order of Ed25519, for a signature whose S is not below it.
ED25519_ORDER = 2**252 + 27742317777372353535851937790883648493
string = fido.string


def mpint(value: int) -> bytes:
    """``value`` as an RFC 4251 mpint, in its one spelling."""
    if value == 0:
        return string(b"")
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    return string(raw)


@dataclass
class Authenticator:
    """A test FIDO2 credential: its key, its type and its application."""

    id: str
    kind: str  # "ed25519" or "ecdsa"
    seed: int
    application: bytes = APPLICATION
    ed: ed25519.Ed25519PrivateKey | None = field(default=None, repr=False)
    ec: ec.EllipticCurvePrivateKey | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        material = hashlib.sha256(f"{self.id}:{self.seed}".encode()).digest()
        if self.kind == "ed25519":
            self.ed = ed25519.Ed25519PrivateKey.from_private_bytes(material)
        else:
            self.ec = ec.derive_private_key(
                int.from_bytes(material, "big") % (N - 1) + 1, ec.SECP256R1()
            )

    @property
    def key_type(self) -> bytes:
        return fido.ED25519 if self.kind == "ed25519" else fido.ECDSA

    def blob(self, *, key_type: bytes | None = None, curve: bytes = b"nistp256") -> bytes:
        if self.kind == "ed25519":
            raw = self.ed.public_key().public_bytes(  # type: ignore[union-attr]
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
            return string(key_type or fido.ED25519) + string(raw) + string(self.application)
        point = self.ec.public_key().public_bytes(  # type: ignore[union-attr]
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return (
            string(key_type or fido.ECDSA)
            + string(curve)
            + string(point)
            + string(self.application)
        )

    def line(self) -> str:
        return f"{self.key_type.decode()} {base64.b64encode(self.blob()).decode()} {self.id}"

    def sign(
        self,
        message: bytes,
        *,
        flags: int = fido.FLAGS,
        counter: int = 1,
        namespace: bytes = fido.NAMESPACE,
        reserved: bytes = b"",
        hash_algorithm: bytes = fido.HASH_ALGORITHM,
        version: int = 1,
        high_s: bool = False,
        public: bytes | None = None,
        signed_over: bytes | None = None,
    ) -> bytes:
        """The SSHSIG blob of a signature over ``message``, made as an authenticator does."""
        digest = (hashlib.sha512 if hash_algorithm == b"sha512" else hashlib.sha256)(
            signed_over if signed_over is not None else message
        ).digest()
        data = (
            b"SSHSIG"
            + string(namespace)
            + string(reserved)
            + string(hash_algorithm)
            + string(digest)
        )
        signed = fido.authenticated(self.application, flags, counter, data)
        if self.kind == "ed25519":
            body = string(self.ed.sign(signed))  # type: ignore[union-attr]
        else:
            der = self.ec.sign(signed, ec.ECDSA(hashes.SHA256(), deterministic_signing=True))  # type: ignore[union-attr]
            r, s = decode_dss_signature(der)
            s = min(s, N - s)  # low S, as OpenSSH writes it
            if high_s:
                s = N - s
            body = string(mpint(r) + mpint(s))
        inner = string(self.key_type) + body + bytes([flags]) + counter.to_bytes(4, "big")
        return (
            b"SSHSIG"
            + version.to_bytes(4, "big")
            + string(public if public is not None else self.blob())
            + string(namespace)
            + string(reserved)
            + string(hash_algorithm)
            + string(inner)
        )


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


ED = Authenticator("release-ed", "ed25519", 1)
EC = Authenticator("release-ec", "ecdsa", 2)
ROOT = Authenticator("root-ed", "ed25519", 3)
STRAY = Authenticator("not-enrolled", "ed25519", 4)
ELSEWHERE = Authenticator("release-elsewhere", "ed25519", 5, application=b"ssh:")
ENROLLED = (ED, EC, ELSEWHERE)
AUTHORITIES = {
    "deployment": DEPLOYMENT,
    "version": 1,
    "root_keys": [{"id": ROOT.id, "public_key": ROOT.line()}],
    "release_keys": [{"id": a.id, "public_key": a.line()} for a in ENROLLED],
}


def authorities() -> fido.Authorities:
    return fido.Authorities.of(
        DEPLOYMENT,
        1,
        root={k["id"]: k["public_key"] for k in AUTHORITIES["root_keys"]},
        release={k["id"]: k["public_key"] for k in AUTHORITIES["release_keys"]},
    )


def bytes_of(value: Any) -> bytes:
    """A document as canonical bytes: what a signer signs and a reader reads."""
    return c14n.of_value(value).canonical


# -- signatures (§3) --------------------------------------------------------------------------

MESSAGE = b'{"a":"the bytes a manifest signs"}'


def _replace_inner(blob: bytes, make: Any) -> bytes:
    """A signature blob whose inner signature string is ``make(inner)``."""
    reader = fido._Bytes(blob)
    head = reader.take(10)
    parts = [reader.string() for _ in range(5)]
    parts[4] = make(parts[4])
    return head + b"".join(string(p) for p in parts)


def _ed_with(blob: bytes, signature: bytes) -> bytes:
    """An Ed25519 signature blob with its 64 signature bytes replaced."""

    def make(inner: bytes) -> bytes:
        reader = fido._Bytes(inner)
        kind = reader.string()
        reader.string()
        rest = reader.data[reader.at :]
        return string(kind) + string(signature) + rest

    return _replace_inner(blob, make)


def _ec_with(blob: bytes, pair: bytes) -> bytes:
    """An ECDSA signature blob with its (r, s) string's content replaced."""

    def make(inner: bytes) -> bytes:
        reader = fido._Bytes(inner)
        kind = reader.string()
        reader.string()
        rest = reader.data[reader.at :]
        return string(kind) + string(pair) + rest

    return _replace_inner(blob, make)


def _ec_pair(blob: bytes) -> tuple[int, int]:
    reader = fido._Bytes(blob)
    reader.take(10)
    inner = fido._Bytes([reader.string() for _ in range(5)][4])
    inner.string()
    pair = fido._Bytes(inner.string())
    return int.from_bytes(pair.string(), "big"), int.from_bytes(pair.string(), "big")


def signature_vectors() -> list[dict[str, Any]]:
    good_ed = ED.sign(MESSAGE)
    good_ec = EC.sign(MESSAGE)
    r, s = _ec_pair(good_ec)
    rows: list[dict[str, Any]] = []

    def row(
        name: str,
        rule: str,
        signature: str | bytes,
        *,
        role: str = "release",
        counters: dict[str, int] | None = None,
        message: bytes = MESSAGE,
        cause: str | None = None,
        credential: str | None = None,
        counter: int | None = None,
    ) -> None:
        text = signature if isinstance(signature, str) else b64(signature)
        expect: dict[str, Any] = (
            {"cause": cause} if cause else {"credential": credential, "counter": counter}
        )
        rows.append(
            {
                "name": name,
                "rule": rule,
                "message": b64(message),
                "signature": text,
                "role": role,
                "counters": counters or {},
                "expect": expect,
            }
        )

    # Signatures that count.
    row("ed25519, touch and PIN", "counts", good_ed, credential=ED.id, counter=1)
    row("ecdsa P-256, touch and PIN", "counts", good_ec, credential=EC.id, counter=1)
    row(
        "ed25519, counter 0 after 0",
        "counts",
        ED.sign(MESSAGE, counter=0),
        counters={ED.id: 0},
        credential=ED.id,
        counter=0,
    )
    row(
        "ed25519, counter 1 after 0",
        "counts",
        ED.sign(MESSAGE, counter=1),
        counters={ED.id: 0},
        credential=ED.id,
        counter=1,
    )
    row(
        "ecdsa, counter 4294967295 after 7",
        "counts",
        EC.sign(MESSAGE, counter=2**32 - 1),
        counters={EC.id: 7},
        credential=EC.id,
        counter=2**32 - 1,
    )
    row(
        "ed25519, an empty message",
        "counts",
        ED.sign(b""),
        message=b"",
        credential=ED.id,
        counter=1,
    )
    row(
        "ed25519, another credential's counter is not this one's",
        "counts",
        ED.sign(MESSAGE, counter=1),
        counters={EC.id: 9},
        credential=ED.id,
        counter=1,
    )
    # 1. Base64 in its one spelling.
    text = b64(good_ed)
    row("not base64", "1", "!" + text[1:], cause="signature-malformed")
    row("a line break inside", "1", text[:40] + "\n" + text[40:], cause="signature-malformed")
    row("padding missing", "1", text.rstrip("="), cause="signature-malformed")
    row("a non-zero padding bit", "1", _padding_bit_set(text), cause="signature-malformed")
    row(
        "armour",
        "1",
        "-----BEGIN SSH SIGNATURE-----\n" + text + "\n-----END SSH SIGNATURE-----\n",
        cause="signature-malformed",
    )
    row("empty", "1", "", cause="signature-malformed")
    # 2. to 4. The SSHSIG.
    row("not SSHSIG", "2", b"SSHSIX" + good_ed[6:], cause="signature-malformed")
    row("only the magic", "2", b"SSHSIG", cause="signature-malformed")
    row("version 2", "3", ED.sign(MESSAGE, version=2), cause="sshsig-version")
    row("a byte after the five strings", "4", good_ed + b"\x00", cause="signature-malformed")
    row("the last string cut short", "4", good_ed[:-1], cause="signature-malformed")
    # 5. and 6. The public key.
    plain = string(b"ssh-ed25519") + string(bytes(32))
    row("a plain ssh-ed25519 key", "5", ED.sign(MESSAGE, public=plain), cause="not-a-security-key")
    p384 = (
        string(b"sk-ecdsa-sha2-nistp384@openssh.com")
        + string(b"nistp384")
        + string(b"\x04" + bytes(96))
        + string(APPLICATION)
    )
    row("a P-384 security key", "5", ED.sign(MESSAGE, public=p384), cause="key-type-not-allowed")
    row("an empty public key", "5", ED.sign(MESSAGE, public=b""), cause="signature-malformed")
    row(
        "an ed25519 key of 31 bytes",
        "6",
        ED.sign(MESSAGE, public=string(fido.ED25519) + string(bytes(31)) + string(APPLICATION)),
        cause="signature-malformed",
    )
    row(
        "an ecdsa key on another curve name",
        "6",
        EC.sign(MESSAGE, public=EC.blob(curve=b"nistp384")),
        cause="signature-malformed",
    )
    compressed = (
        string(fido.ECDSA) + string(b"nistp256") + string(b"\x02" + bytes(32)) + string(APPLICATION)
    )
    row(
        "an ecdsa point compressed",
        "6",
        EC.sign(MESSAGE, public=compressed),
        cause="signature-malformed",
    )
    row(
        "a byte after the application",
        "6",
        ED.sign(MESSAGE, public=ED.blob() + b"\x00"),
        cause="signature-malformed",
    )
    # 7. to 12.
    row("a key not enrolled", "7", STRAY.sign(MESSAGE), cause="key-not-enrolled")
    row("a root key signing an act", "8", ROOT.sign(MESSAGE), cause="key-wrong-role")
    row(
        "a release key used as a root key",
        "8",
        ED.sign(MESSAGE),
        role="root",
        cause="key-wrong-role",
    )
    row(
        "an enrolled key for another application",
        "9",
        ELSEWHERE.sign(MESSAGE),
        cause="wrong-application",
    )
    row("another namespace", "10", ED.sign(MESSAGE, namespace=b"file"), cause="wrong-namespace")
    row("reserved not empty", "11", ED.sign(MESSAGE, reserved=b"x"), cause="reserved-not-empty")
    row("sha256 inside", "12", ED.sign(MESSAGE, hash_algorithm=b"sha256"), cause="hash-not-sha512")
    # 13. The signature blob.
    row(
        "the signature's type is the other key type",
        "13",
        _replace_inner(good_ed, lambda inner: string(fido.ECDSA) + inner[4 + len(fido.ED25519) :]),
        cause="signature-malformed",
    )
    row(
        "an ed25519 signature of 63 bytes",
        "13",
        _replace_inner(
            good_ed, lambda inner: string(fido.ED25519) + string(bytes(63)) + inner[-5:]
        ),
        cause="signature-malformed",
    )
    row(
        "no counter",
        "13",
        _replace_inner(good_ed, lambda inner: inner[:-4]),
        cause="signature-malformed",
    )
    row(
        "a byte after the counter",
        "13",
        _replace_inner(good_ed, lambda inner: inner + b"\x00"),
        cause="signature-malformed",
    )
    row(
        "r with a leading zero it does not need",
        "13",
        _ec_with(good_ec, string(b"\x00" + (1).to_bytes(1, "big")) + mpint(s)),
        cause="signature-malformed",
    )
    row("r zero", "13", _ec_with(good_ec, mpint(0) + mpint(s)), cause="signature-malformed")
    row("r the order", "13", _ec_with(good_ec, mpint(N) + mpint(s)), cause="signature-malformed")
    row(
        "s negative",
        "13",
        _ec_with(good_ec, mpint(r) + string(b"\x80" + bytes(31))),
        cause="signature-malformed",
    )
    row(
        "a third mpint",
        "13",
        _ec_with(good_ec, mpint(r) + mpint(s) + mpint(1)),
        cause="signature-malformed",
    )
    # 14. to 17. The flags byte.
    for flags, rule, cause in (
        (0x00, "14", "no-user-presence"),
        (0x04, "14", "no-user-presence"),
        (0x01, "15", "no-user-verification"),
        (0x0D, "16", "backed-up-credential"),
        (0x15, "16", "backed-up-credential"),
        (0x1D, "16", "backed-up-credential"),
        (0x07, "17", "flag-not-allowed"),
        (0x25, "17", "flag-not-allowed"),
        (0x45, "17", "flag-not-allowed"),
        (0x85, "17", "flag-not-allowed"),
    ):
        row(f"ed25519 flags {flags:#04x}", rule, ED.sign(MESSAGE, flags=flags), cause=cause)
        row(f"ecdsa flags {flags:#04x}", rule, EC.sign(MESSAGE, flags=flags), cause=cause)
    # 18. and 19.
    row("a high s", "18", EC.sign(MESSAGE, high_s=True), cause="high-s")
    row(
        "ed25519 over another message",
        "19",
        ED.sign(MESSAGE, signed_over=b"another"),
        cause="signature-invalid",
    )
    row(
        "ecdsa over another message",
        "19",
        EC.sign(MESSAGE, signed_over=b"another"),
        cause="signature-invalid",
    )
    sig64 = _ed_signature(good_ed)
    big_s = (int.from_bytes(sig64[32:], "little") + ED25519_ORDER).to_bytes(32, "little")
    row(
        "ed25519 with S not below the group order",
        "19",
        _ed_with(good_ed, sig64[:32] + big_s),
        cause="signature-invalid",
    )
    row(
        "ed25519 with R changed",
        "19",
        _ed_with(good_ed, bytes([sig64[0] ^ 1]) + sig64[1:]),
        cause="signature-invalid",
    )
    row(
        "ecdsa with s changed",
        "19",
        _ec_with(good_ec, mpint(r) + mpint(s - 1 if s > 1 else s + 1)),
        cause="signature-invalid",
    )
    row(
        "ed25519 counter changed after signing",
        "19",
        _replace_inner(good_ed, lambda inner: inner[:-1] + bytes([inner[-1] ^ 1])),
        cause="signature-invalid",
    )
    # 20. The counter.
    row(
        "ed25519, counter 5 after 5",
        "20",
        ED.sign(MESSAGE, counter=5),
        counters={ED.id: 5},
        cause="counter-not-risen",
    )
    row(
        "ed25519, counter 4 after 5",
        "20",
        ED.sign(MESSAGE, counter=4),
        counters={ED.id: 5},
        cause="counter-not-risen",
    )
    row(
        "ecdsa, counter 0 after 3",
        "20",
        EC.sign(MESSAGE, counter=0),
        counters={EC.id: 3},
        cause="counter-not-risen",
    )
    # Found by FB-485's adversaries: rules no vector held.
    row(
        "an ecdsa point of 65 bytes with another prefix",
        "6",
        EC.sign(MESSAGE, public=_ec_point_with_prefix(0x07)),
        cause="signature-malformed",
    )
    for name, pair in (
        (
            "s with a leading zero it does not need",
            mpint(r) + string(b"\x00" + s.to_bytes(32, "big")),
        ),
        ("s zero", mpint(r) + mpint(0)),
        ("s the order", mpint(r) + mpint(N)),
        ("s the order plus s", mpint(r) + mpint(N + s)),
    ):
        row(name, "13", _ec_with(good_ec, pair), cause="signature-malformed")
    for name, blob in small_order_ed25519():
        row(name, "19", blob, cause="signature-invalid")
    return rows


ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _padding_bit_set(text: str) -> str:
    """Another spelling of the same bytes: the lowest padding bit of the last character set."""
    padded = len(text) - len(text.rstrip("="))
    assert padded, "the signature's length leaves no padding bits"
    at = len(text) - padded - 1
    return text[:at] + ALPHABET[ALPHABET.index(text[at]) | 1] + text[at + 1 :]


def _ec_point_with_prefix(prefix: int) -> bytes:
    """EC's key blob with the point's first byte replaced: 65 bytes, not an uncompressed point."""
    point = EC.ec.public_key().public_bytes(  # type: ignore[union-attr]
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return (
        string(fido.ECDSA)
        + string(b"nistp256")
        + string(bytes([prefix]) + point[1:])
        + string(APPLICATION)
    )


# -- Ed25519 by hand: only to make signatures a cofactored check counts and Forge refuses ------

P25519 = 2**255 - 19
D25519 = -121665 * pow(121666, -1, P25519) % P25519
Point = tuple[int, int, int, int]
IDENTITY: Point = (0, 1, 1, 0)


def _add(one: Point, two: Point) -> Point:
    x1, y1, z1, t1 = one
    x2, y2, z2, t2 = two
    a, b = (y1 - x1) * (y2 - x2) % P25519, (y1 + x1) * (y2 + x2) % P25519
    c, d = t1 * 2 * D25519 * t2 % P25519, z1 * 2 * z2 % P25519
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % P25519, g * h % P25519, f * g % P25519, e * h % P25519)


def _times(scalar: int, point: Point) -> Point:
    found = IDENTITY
    while scalar:
        if scalar & 1:
            found = _add(found, point)
        point = _add(point, point)
        scalar >>= 1
    return found


def _encode(point: Point) -> bytes:
    x, y, z, _ = point
    inverse = pow(z, -1, P25519)
    x, y = x * inverse % P25519, y * inverse % P25519
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decode(data: bytes) -> Point | None:
    y = int.from_bytes(data, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    if y >= P25519:
        return None
    square = (y * y - 1) * pow(D25519 * y * y + 1, -1, P25519) % P25519
    x = pow(square, (P25519 + 3) // 8, P25519)
    if (x * x - square) % P25519:
        x = x * pow(2, (P25519 - 1) // 4, P25519) % P25519
    if (x * x - square) % P25519 or (x == 0 and sign):
        return None
    if x & 1 != sign:
        x = P25519 - x
    return (x, y, 1, x * y % P25519)


BASE = _decode((4 * pow(5, -1, P25519) % P25519).to_bytes(32, "little"))
#: A point of order 8, and the point of order 2, (0, -1): torsion a cofactored check ignores.
EIGHT = _decode(bytes.fromhex("c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a"))
TWO = _decode((P25519 - 1).to_bytes(32, "little"))


def _cofactored(public: bytes, data: bytes, signature: bytes) -> bool:
    """RFC 8032 §5.1.7's check with the factor 8: the reading the definition rules out."""
    a, r = _decode(public), _decode(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if a is None or r is None or s >= ED25519_ORDER or BASE is None:
        return False
    k = int.from_bytes(hashlib.sha512(signature[:32] + public + data).digest(), "little")
    k %= ED25519_ORDER
    return _encode(_times(8, _times(s, BASE))) == _encode(_times(8, _add(r, _times(k, a))))


def small_order_ed25519() -> list[tuple[str, bytes]]:
    """Two signatures made with ED's own key that a cofactored check counts (asserted here)
    and the definition's check refuses: R with a point of order 8 added, and R the point of
    order 2. Only the key's holder can make them; an authenticator never does."""
    assert BASE is not None and EIGHT is not None and TWO is not None
    assert _encode(_times(8, EIGHT)) == _encode(IDENTITY) != _encode(_times(4, EIGHT))
    seed = ED.ed.private_bytes(  # type: ignore[union-attr]
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    expanded = hashlib.sha512(seed).digest()
    secret = (int.from_bytes(expanded[:32], "little") & ((1 << 254) - 8)) | (1 << 254)
    public = ED.ed.public_key().public_bytes(  # type: ignore[union-attr]
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    assert _encode(_times(secret, BASE)) == public
    signed = fido.authenticated(APPLICATION, fido.FLAGS, 1, fido.signed_data(MESSAGE))
    nonce = int.from_bytes(hashlib.sha512(b"forge-approval vectors" + signed).digest(), "little")
    nonce %= ED25519_ORDER
    found = []
    for name, point, r in (
        ("ed25519 R with a point of order 8 added", _add(_times(nonce, BASE), EIGHT), nonce),
        ("ed25519 R the point of order 2", TWO, 0),
    ):
        encoded = _encode(point)
        k = int.from_bytes(hashlib.sha512(encoded + public + signed).digest(), "little")
        k %= ED25519_ORDER
        signature = encoded + ((r + k * secret) % ED25519_ORDER).to_bytes(32, "little")
        assert _cofactored(public, signed, signature), name
        found.append((name, _ed_with(ED.sign(MESSAGE), signature)))
    return found


def _ed_signature(blob: bytes) -> bytes:
    reader = fido._Bytes(blob)
    reader.take(10)
    inner = fido._Bytes([reader.string() for _ in range(5)][4])
    inner.string()
    return inner.string()


# -- chains and records (§4 to §6) ------------------------------------------------------------

SPEC = {"kind": "spec", "framework": "facts", "id": "forge-ot"}
LIST = {"kind": "list", "framework": None, "id": "hard-limits"}
GAP = {"kind": "gap", "framework": None, "id": "facts-evidence-identity"}


def record(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "form": "forge-approval/1",
        "authority": DEPLOYMENT,
        "subject": SPEC,
        "binds": "forge-ot",
        "content": {"hash": "a" * 64, "method": "sha256-c14n-v1"},
        "schema": {"version": "0.2.0", "hash": "b" * 64},
        "run": {
            "runner": "facts",
            "version": "1.0.0",
            "outcome": "PASS",
            "verdicts": "c" * 64,
            "not_run": [],
        },
        "seq": 1,
        "scope": "repository",
        "signer": {"id": "owner", "name": "The Owner", "role": "owner"},
        "meaning": "released",
    }
    value.update(changes)
    return value


def list_record(**changes: Any) -> dict[str, Any]:
    return record(
        subject=LIST,
        binds=None,
        schema=None,
        run=None,
        content={"hash": "d" * 64, "method": "sha256-c14n-v1"},
        **changes,
    )


def hash_of(value: dict[str, Any]) -> str:
    return c14n.of_value(value).digest


def manifest(
    place: int,
    previous: str | None,
    approved: list[Any],
    withdrawn: list[Any] | None = None,
    *,
    signers: tuple[tuple[Authenticator, int], ...] = ((ED, 1),),
    sign_kwargs: dict[str, Any] | None = None,
    **changes: Any,
) -> bytes:
    """A manifest's bytes, signed over its signed bytes by each signer at its counter."""
    value: dict[str, Any] = {
        "form": "forge-manifest/1",
        "deployment": DEPLOYMENT,
        "authorities_version": 1,
        "number": place,
        "previous": previous,
        "approved": [{"subject": s, "records": h} for s, h in approved],
        "withdrawn": [{"subject": s, "records": h} for s, h in (withdrawn or [])],
    }
    value.update(changes)
    signed = bytes_of(value)
    value["signatures"] = [
        b64(a.sign(signed, counter=c, **(sign_kwargs or {}))) for a, c in signers
    ]
    return bytes_of(value)


def digest_of(data: bytes) -> str:
    """A manifest's digest: the whole manifest, its signatures included (§5.2)."""
    return c14n.read(data).digest


def with_signatures(data: bytes, signatures: list[Any]) -> bytes:
    """A manifest's bytes with its signatures replaced."""
    value = json.loads(data)
    value["signatures"] = signatures
    return bytes_of(value)


R1 = record()
R2 = record(seq=2, content={"hash": "e" * 64, "method": "sha256-c14n-v1"})
RF = record(run={**R1["run"], "outcome": "FAIL"})
RL = list_record()
H1, H2, HL = hash_of(R1), hash_of(R2), hash_of(RL)
M1 = manifest(1, None, [(SPEC, [H1]), (LIST, [HL])])
M2 = manifest(2, digest_of(M1), [(SPEC, [H2])], [(SPEC, [H1])], signers=((ED, 2), (EC, 1)))
D1, D2 = digest_of(M1), digest_of(M2)
#: Manifest 2 with ED's signature taken off: its digest changes, so the chain binds counters.
M2_STRIPPED = with_signatures(M2, json.loads(M2)["signatures"][1:])
RG = record(subject=GAP, binds=None, schema=None, run=None)
M3_AFTER_M2 = manifest(3, D2, [(GAP, [hash_of(RG)])], signers=((ED, 2),))
M3_AFTER_STRIPPED = manifest(3, digest_of(M2_STRIPPED), [(GAP, [hash_of(RG)])], signers=((ED, 2),))
#: Names in other scripts, at the length limit counted in code points.
NAMED = {"kind": "spec", "framework": "facts", "id": "\u00e9" * 256}
RN = record(subject=NAMED, signer={"id": "owner", "name": "\u20ac" * 256, "role": "owner"})
M_NAMES = manifest(1, None, [(NAMED, [hash_of(RN)])])


def chain_vectors() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def good(
        name: str,
        manifests: list[bytes],
        approved: dict[str, list[str]],
        withdrawn: list[str],
        counters: dict[str, int],
    ) -> None:
        rows.append(
            {
                "name": name,
                "manifests": [b64(m) for m in manifests],
                "expect": {
                    "digests": [digest_of(m) for m in manifests],
                    "approved": approved,
                    "withdrawn": withdrawn,
                    "counters": counters,
                },
            }
        )

    def bad(name: str, rule: str, manifests: list[bytes], cause: str, number: int) -> None:
        rows.append(
            {
                "name": name,
                "rule": rule,
                "manifests": [b64(m) for m in manifests],
                "expect": {"cause": cause, "number": number},
            }
        )

    key = json.dumps
    good(
        "one act",
        [M1],
        {key(SPEC, sort_keys=True): [H1], key(LIST, sort_keys=True): [HL]},
        [],
        {ED.id: 1},
    )
    good(
        "two acts, a withdrawal",
        [M1, M2],
        {key(SPEC, sort_keys=True): sorted([H1, H2]), key(LIST, sort_keys=True): [HL]},
        [H1],
        {ED.id: 2, EC.id: 1},
    )
    good("no manifest", [], {}, [], {})
    good(
        "a failed run approved",
        [manifest(1, None, [(SPEC, [hash_of(RF)])])],
        {key(SPEC, sort_keys=True): [hash_of(RF)]},
        [],
        {ED.id: 1},
    )
    good(
        "a record listed under another subject",
        [manifest(1, None, [(LIST, [H1])])],
        {key(LIST, sort_keys=True): [H1]},
        [],
        {ED.id: 1},
    )
    bad("not read by the hash form", "1", [M1[:-1] + b',"form":1}'], "manifest-unreadable", 1)
    bad(
        "a member missing",
        "2",
        [bytes_of({k: v for k, v in json.loads(M1).items() if k != "withdrawn"})],
        "manifest-malformed",
        1,
    )
    bad("a member more", "2", [manifest(1, None, [(SPEC, [H1])], extra=1)], "manifest-malformed", 1)
    bad(
        "manifest 1 names a previous",
        "2",
        [manifest(1, "0" * 64, [(SPEC, [H1])])],
        "manifest-malformed",
        1,
    )
    bad("an empty list of records", "2", [manifest(1, None, [(SPEC, [])])], "manifest-malformed", 1)
    bad(
        "a spec with no framework",
        "2",
        [manifest(1, None, [({"kind": "spec", "framework": None, "id": "x"}, [H1])])],
        "manifest-malformed",
        1,
    )
    bad(
        "a list with a framework",
        "2",
        [manifest(1, None, [({"kind": "list", "framework": "facts", "id": "x"}, [H1])])],
        "manifest-malformed",
        1,
    )
    bad(
        "an upper-case hash",
        "2",
        [manifest(1, None, [(SPEC, [H1.upper()])])],
        "manifest-malformed",
        1,
    )
    bad(
        "seventeen signatures",
        "2",
        [manifest(1, None, [(SPEC, [H1])], signers=((ED, 1),) * 17)],
        "manifest-malformed",
        1,
    )
    bad(
        "number as a decimal",
        "2",
        [manifest(1, None, [(SPEC, [H1])], number=1.0)],
        "manifest-malformed",
        1,
    )
    bad(
        "another deployment",
        "3",
        [manifest(1, None, [(SPEC, [H1])], deployment="other")],
        "other-deployment",
        1,
    )
    bad(
        "another authorities version",
        "4",
        [manifest(1, None, [(SPEC, [H1])], authorities_version=2)],
        "other-authorities-version",
        1,
    )
    bad("number 2 first", "5", [manifest(2, "0" * 64, [(SPEC, [H1])])], "number-not-next", 1)
    bad(
        "number 3 after 1",
        "5",
        [M1, manifest(3, D1, [(SPEC, [H2])], signers=((ED, 2),))],
        "number-not-next",
        2,
    )
    bad(
        "previous not the last",
        "6",
        [M1, manifest(2, "0" * 64, [(SPEC, [H2])], signers=((ED, 2),))],
        "previous-not-last",
        2,
    )
    bad("nothing approved or withdrawn", "7", [manifest(1, None, [])], "empty-act", 1)
    bad(
        "one subject twice",
        "8",
        [manifest(1, None, [(SPEC, [H1]), (SPEC, [H2])])],
        "subject-twice",
        1,
    )
    bad(
        "one subject twice withdrawn",
        "8",
        [M1, manifest(2, D1, [], [(SPEC, [H1]), (SPEC, [H1])], signers=((ED, 2),))],
        "subject-twice",
        2,
    )
    bad("one record twice", "9", [manifest(1, None, [(SPEC, [H1, H1])])], "record-twice", 1)
    bad(
        "one record approved and withdrawn at once",
        "9",
        [manifest(1, None, [(SPEC, [H1])], [(LIST, [H1])])],
        "record-twice",
        1,
    )
    bad(
        "a record approved again",
        "10",
        [M1, manifest(2, D1, [(SPEC, [H1])], signers=((ED, 2),))],
        "record-already-listed",
        2,
    )
    bad(
        "a record approved again for another subject",
        "10",
        [M1, manifest(2, D1, [(GAP, [H1])], signers=((ED, 2),))],
        "record-already-listed",
        2,
    )
    bad(
        "withdrawing what was never approved",
        "11",
        [M1, manifest(2, D1, [], [(SPEC, [H2])], signers=((ED, 2),))],
        "withdrawal-not-approved",
        2,
    )
    bad(
        "withdrawing under another subject",
        "11",
        [M1, manifest(2, D1, [], [(LIST, [H1])], signers=((ED, 2),))],
        "withdrawal-not-approved",
        2,
    )
    bad(
        "withdrawing twice",
        "11",
        [M1, M2, manifest(3, D2, [], [(SPEC, [H1])], signers=((ED, 3),))],
        "withdrawal-not-approved",
        3,
    )
    bad("no signature", "12", [manifest(1, None, [(SPEC, [H1])], signers=())], "unsigned", 1)
    bad(
        "one key twice",
        "13",
        [manifest(1, None, [(SPEC, [H1])], signers=((ED, 1), (ED, 2)))],
        "key-twice",
        1,
    )
    bad(
        "a signature without touch",
        "13",
        [manifest(1, None, [(SPEC, [H1])], sign_kwargs={"flags": 0x04})],
        "no-user-presence",
        1,
    )
    bad(
        "a signature by a root key",
        "13",
        [manifest(1, None, [(SPEC, [H1])], signers=((ROOT, 1),))],
        "key-wrong-role",
        1,
    )
    bad(
        "the counter not risen across acts",
        "13",
        [M1, manifest(2, D1, [(SPEC, [H2])], signers=((ED, 1),))],
        "counter-not-risen",
        2,
    )
    signed_then_changed = json.loads(M1)
    signed_then_changed["approved"][0]["records"] = [H2]
    bad(
        "a manifest changed after it was signed",
        "13",
        [bytes_of(signed_then_changed)],
        "signature-invalid",
        1,
    )
    # Found by FB-485's adversaries: rules no vector held, and orders the text left open.
    bad(
        "a deployment that is not a name",
        "2",
        [manifest(1, None, [(SPEC, [H1])], deployment="Test-Deployment")],
        "manifest-malformed",
        1,
    )
    bad(
        "authorities version 0",
        "2",
        [manifest(1, None, [(SPEC, [H1])], authorities_version=0)],
        "manifest-malformed",
        1,
    )
    bad(
        "manifest 2 with no previous",
        "2",
        [M1, manifest(2, None, [(SPEC, [H2])], signers=((ED, 2),))],
        "manifest-malformed",
        2,
    )
    bad(
        "a signature that is not a string", "2", [with_signatures(M1, [1])], "manifest-malformed", 1
    )
    bad(
        "a signature that is not base64",
        "13",
        [with_signatures(M1, ["!!!"])],
        "signature-malformed",
        1,
    )
    other = manifest(1, None, [(SPEC, [H1])], deployment="other")
    bad(
        "a signature that is not base64, another deployment",
        "3",
        [with_signatures(other, ["!!!"])],
        "other-deployment",
        1,
    )
    first = json.loads(M1)["signatures"][0]
    bad(
        "one key twice, then a signature that is not base64",
        "13",
        [with_signatures(M1, [first, first, "!!!"])],
        "key-twice",
        1,
    )
    bad(
        "a signature taken off an accepted manifest",
        "6",
        [M1, M2_STRIPPED, M3_AFTER_M2],
        "previous-not-last",
        3,
    )
    good(
        "names in other scripts",
        [M_NAMES],
        {key(NAMED, sort_keys=True): [hash_of(RN)]},
        [],
        {ED.id: 1},
    )
    return rows


def present(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "content_hash": "a" * 64,
        "schema": {"version": "0.2.0", "hash": "b" * 64},
        "binds": "forge-ot",
        "main_seq": 1,
        "run_let_through": True,
    }
    value.update(changes)
    return value


def record_vectors() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def row(
        name: str,
        rule: str,
        data: bytes,
        now: dict[str, Any],
        *,
        chain: str = "one act",
        cause: str | None = None,
    ) -> None:
        rows.append(
            {
                "name": name,
                "rule": rule,
                "chain": chain,
                "record": b64(data),
                "present": now,
                "expect": {"cause": cause} if cause else {"counts": True},
            }
        )

    row("a spec's record", "counts", bytes_of(R1), present())
    row(
        "a list's record, no schema and no run",
        "counts",
        bytes_of(RL),
        present(content_hash="d" * 64, schema=None, binds=None, run_let_through=False),
    )
    row(
        "the newer record after a withdrawal",
        "counts",
        bytes_of(R2),
        present(content_hash="e" * 64, main_seq=2),
        chain="two acts, a withdrawal",
    )
    row("seq above main", "counts", bytes_of(R1), present(main_seq=0))
    row(
        "not read by the hash form",
        "1",
        bytes_of(R1)[:-1] + b',"seq":2}',
        present(),
        cause="record-unreadable",
    )
    for name, value in (
        ("a member missing", {k: v for k, v in R1.items() if k != "scope"}),
        ("a member more", {**R1, "approved_at": "2026-12-09"}),
        ("another form", record(form="forge-approval/2")),
        ("seq 0", record(seq=0)),
        ("seq true", record(seq=True)),
        ("an unknown meaning", record(meaning="accept-expired")),
        ("an unknown kind", record(subject={"kind": "view", "framework": "futs", "id": "x"})),
        ("a run's outcome unknown", record(run={**R1["run"], "outcome": "PASSED"})),
        ("a gap not run without its gap", record(run={**R1["run"], "not_run": [{"check": "x"}]})),
        ("another method", record(content={"hash": "a" * 64, "method": "sha256-jcs"})),
        ("a scope of no hub", record(scope="hub:")),
        ("an id of 257 characters", record(subject={**SPEC, "id": "x" * 257})),
        ("a signer's name empty", record(signer={"id": "owner", "name": "", "role": "owner"})),
    ):
        row(name, "2", bytes_of(value), present(), cause="record-malformed")
    row(
        "another authority",
        "3",
        bytes_of(record(authority="other")),
        present(),
        cause="other-authority",
    )
    row("never approved", "4", bytes_of(record(seq=3)), present(), cause="not-listed")
    row(
        "approved under another subject",
        "4",
        bytes_of(record(subject=GAP, binds=None)),
        present(binds=None),
        cause="not-listed",
    )
    row(
        "withdrawn",
        "5",
        bytes_of(R1),
        present(main_seq=2),
        chain="two acts, a withdrawal",
        cause="withdrawn",
    )
    row(
        "its content changed",
        "6",
        bytes_of(R1),
        present(content_hash="f" * 64),
        cause="content-changed",
    )
    row(
        "its schema released again",
        "7",
        bytes_of(R1),
        present(schema={"version": "0.2.0", "hash": "f" * 64}),
        cause="schema-changed",
    )
    row(
        "its schema version moved",
        "7",
        bytes_of(R1),
        present(schema={"version": "0.3.0", "hash": "b" * 64}),
        cause="schema-changed",
    )
    row(
        "a schema where it had none",
        "7",
        bytes_of(RL),
        present(content_hash="d" * 64, binds=None),
        cause="schema-changed",
    )
    row(
        "moved to another module",
        "8",
        bytes_of(R1),
        present(binds="forge-wms"),
        cause="binding-changed",
    )
    row("seq below main", "9", bytes_of(R1), present(main_seq=2), cause="seq-below-main")
    row(
        "a run the gate does not let through now",
        "10",
        bytes_of(R1),
        present(run_let_through=False),
        cause="run-not-let-through",
    )
    row(
        "a failed run, though the gate would let it through",
        "10",
        bytes_of(RF),
        present(),
        chain="a failed run approved",
        cause="run-not-let-through",
    )
    row(
        "listed under another subject",
        "4",
        bytes_of(R1),
        present(),
        chain="a record listed under another subject",
        cause="not-listed",
    )
    # Found by FB-485's adversaries: rules no vector held.
    for name, value in (
        ("binds not a name", record(binds="Forge-OT")),
        (
            "a content hash in upper case",
            record(content={"hash": "A" * 64, "method": "sha256-c14n-v1"}),
        ),
        ("a schema version empty", record(schema={"version": "", "hash": "b" * 64})),
        (
            "a schema version of 65 characters",
            record(schema={"version": "1" * 65, "hash": "b" * 64}),
        ),
        ("a schema hash of 63 digits", record(schema={"version": "0.2.0", "hash": "b" * 63})),
        ("a runner not a name", record(run={**R1["run"], "runner": "Facts"})),
        ("a run's version empty", record(run={**R1["run"], "version": ""})),
        ("a run's verdicts not a hash", record(run={**R1["run"], "verdicts": "x" * 64})),
        (
            "a check not run, empty",
            record(run={**R1["run"], "not_run": [{"check": "", "gap": "g"}]}),
        ),
        (
            "a signer's id not a name",
            record(signer={"id": "Owner", "name": "The Owner", "role": "owner"}),
        ),
        ("a signer's role empty", record(signer={"id": "owner", "name": "The Owner", "role": ""})),
        ("an authority not a name", record(authority="Test-Deployment")),
        (
            "an id of 257 characters in another script",
            record(subject={**SPEC, "id": "\u00e9" * 257}),
        ),
    ):
        row(name, "2", bytes_of(value), present(), cause="record-malformed")
    row(
        "names of 256 characters in other scripts",
        "counts",
        bytes_of(RN),
        present(),
        chain="names in other scripts",
    )
    row(
        "a record with a schema, its subject now with none",
        "7",
        bytes_of(R1),
        present(schema=None),
        cause="schema-changed",
    )
    return rows


def extends_vectors() -> list[dict[str, Any]]:
    a, b, c = "1" * 64, "2" * 64, "3" * 64
    return [
        {"name": "the same", "kept": [a, b], "offered": [a, b], "expect": {"taken": True}},
        {"name": "one more", "kept": [a], "offered": [a, b], "expect": {"taken": True}},
        {"name": "nothing kept", "kept": [], "offered": [a], "expect": {"taken": True}},
        {"name": "shorter", "kept": [a, b], "offered": [a], "expect": {"cause": "below-accepted"}},
        {
            "name": "another at the last place",
            "kept": [a, b],
            "offered": [a, c],
            "expect": {"cause": "fork"},
        },
        {
            "name": "another at the first place, and longer",
            "kept": [a],
            "offered": [c, b],
            "expect": {"cause": "fork"},
        },
        {
            "name": "a signature taken off an accepted manifest",
            "kept": [D1, D2],
            "offered": [D1, digest_of(M2_STRIPPED), digest_of(M3_AFTER_STRIPPED)],
            "expect": {"cause": "fork"},
        },
    ]


def document() -> dict[str, Any]:
    return {
        "about": (
            "The vectors of forge-approval/1 (forge-core/docs/fxts/forge-approval-v1.md), "
            "written by tests/approval_vectors.py. Bytes are base64. A signature's answer is a "
            "cause or the credential and counter it counts as; a chain's, a cause and the number "
            "of the manifest refused, or what it holds; a record's, a cause or that it counts "
            "against the named chain; an offered chain's, a cause or that it is taken."
        ),
        "authorities": AUTHORITIES,
        "signatures": signature_vectors(),
        "chains": chain_vectors(),
        "records": record_vectors(),
        "extends": extends_vectors(),
    }


def text() -> str:
    return json.dumps(document(), indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    VECTORS.parent.mkdir(parents=True, exist_ok=True)
    VECTORS.write_text(text(), encoding="ascii")
    print(f"wrote {VECTORS.relative_to(REPO)}")
