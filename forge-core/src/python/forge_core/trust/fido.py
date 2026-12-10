"""The FIDO core: a security-key signature, checked strictly (D-20 SG-9, as §14 AC-6 makes it
precise; ``forge-core/docs/fxts/forge-approval-v1.md`` §3).

A signature is an SSHSIG (OpenSSH ``PROTOCOL.sshsig``, version 1) made by a FIDO2 credential
through OpenSSH (``PROTOCOL.u2f``): ``sk-ssh-ed25519@openssh.com`` or
``sk-ecdsa-sha2-nistp256@openssh.com``. :func:`check` runs the twenty steps of §3.3 in their
order and names the first that fails, by one cause of the governed list ``approval-refusals``.

OpenSSH's own verifier accepts a signature made without a touch, with the backup flags set, or
with a high ECDSA ``s``; those refusals are Forge's, made here. Nothing here reads a clock or
a file: the authorities come from the pinned anchor, and the last counter from the chain.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The namespace and inner hash every approval signature uses (§3.2).
NAMESPACE = b"forge-approval"
HASH_ALGORITHM = b"sha512"
ED25519 = b"sk-ssh-ed25519@openssh.com"
ECDSA = b"sk-ecdsa-sha2-nistp256@openssh.com"
#: The order of P-256: an ECDSA ``s`` above half of it is refused (§3.3 step 18).
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
USER_PRESENT = 0x01
USER_VERIFIED = 0x04
BACKUP = 0x08 | 0x10
#: The one flags byte a signature may carry: user present and user verified.
FLAGS = USER_PRESENT | USER_VERIFIED

Role = Literal["root", "release"]


class Refused(ValueError):  # noqa: N818  (the name the definition gives a refusal)
    """What does not count, by one cause of ``approval-refusals``."""

    def __init__(self, cause: str, detail: str = "") -> None:
        super().__init__(f"{cause}: {detail}" if detail else cause)
        self.cause = cause
        self.detail = detail


@dataclass(frozen=True)
class Credential:
    """A credential the anchor enrols: its id, its role and its key blob (§2)."""

    id: str
    role: Role
    blob: bytes


@dataclass(frozen=True)
class Authorities:
    """What a verifier is given from the pinned anchor (§2)."""

    deployment: str
    version: int
    credentials: tuple[Credential, ...]

    @classmethod
    def of(
        cls, deployment: str, version: int, *, root: dict[str, str], release: dict[str, str]
    ) -> Authorities:
        """From each role's credentials, an id to its OpenSSH public key line. One key enrolled
        under two ids, or in both roles, is refused here: a signature must name one credential."""
        credentials = tuple(Credential(i, "root", key_blob(k)) for i, k in root.items()) + tuple(
            Credential(i, "release", key_blob(k)) for i, k in release.items()
        )
        if len({c.blob for c in credentials}) != len(credentials):
            msg = "one key is enrolled twice"
            raise ValueError(msg)
        return cls(deployment, version, credentials)

    @property
    def application(self) -> bytes:
        """The application every credential of this deployment signs for (§3.3 step 9)."""
        return b"ssh:forge-" + self.deployment.encode("ascii")


@dataclass(frozen=True)
class Counted:
    """A signature that counts: whose it is, and the counter it gave."""

    credential: str
    counter: int


def key_blob(public_key: str) -> bytes:
    """The key blob of an OpenSSH public key line, ``<type> <base64> [comment]``: standard
    base64 in its one spelling, as Go reads it."""
    fields = public_key.split()
    if len(fields) < 2:
        msg = "an OpenSSH public key line is a type and a key"
        raise ValueError(msg)
    try:
        return _decoded(fields[1])
    except Refused:
        msg = "an OpenSSH public key is standard base64 in its one spelling"
        raise ValueError(msg) from None


class _Short(Exception):  # noqa: N818  (internal: the bytes ended, or held more than the layout)
    pass


class _Bytes:
    """Bytes read in OpenSSH's layout: ``string`` is a uint32 length and that many bytes."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.at = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.at + n > len(self.data):
            raise _Short
        part = self.data[self.at : self.at + n]
        self.at += n
        return part

    def uint32(self) -> int:
        return int.from_bytes(self.take(4), "big")

    def byte(self) -> int:
        return self.take(1)[0]

    def string(self) -> bytes:
        return self.take(self.uint32())

    def done(self) -> None:
        if self.at != len(self.data):
            raise _Short


def string(data: bytes) -> bytes:
    """``data`` as an OpenSSH ``string``."""
    return len(data).to_bytes(4, "big") + data


def signed_data(message: bytes) -> bytes:
    """What an SSHSIG signs for ``message`` (§3.2)."""
    return (
        b"SSHSIG"
        + string(NAMESPACE)
        + string(b"")
        + string(HASH_ALGORITHM)
        + string(hashlib.sha512(message).digest())
    )


def authenticated(application: bytes, flags: int, counter: int, data: bytes) -> bytes:
    """The 69 bytes the authenticator signs (§3.2)."""
    return (
        hashlib.sha256(application).digest()
        + bytes([flags])
        + counter.to_bytes(4, "big")
        + hashlib.sha256(data).digest()
    )


def _decoded(text: str) -> bytes:
    """Step 1: standard base64 in its one spelling."""
    malformed = Refused("signature-malformed", "not standard base64 in its one spelling")
    if not isinstance(text, str) or not text.isascii():
        raise malformed
    try:
        raw = base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, ValueError):
        raise malformed from None
    if base64.b64encode(raw).decode("ascii") != text:
        raise malformed
    return raw


def _mpint(data: bytes) -> int:
    """A strict RFC 4251 ``mpint`` that is at least 1 and below the order of P-256."""
    if not data or data[0] & 0x80:
        raise _Short
    if data[0] == 0 and (len(data) == 1 or not data[1] & 0x80):
        raise _Short  # a leading zero it does not need
    value = int.from_bytes(data, "big")
    if not 1 <= value < P256_ORDER:
        raise _Short
    return value


def check(
    signature: str,
    message: bytes,
    authorities: Authorities,
    role: Role,
    counters: Mapping[str, int],
) -> Counted:
    """The signature counts over ``message`` by a key of ``role``, or :class:`Refused` names
    the first of §3.3's twenty steps that fails. ``counters`` holds each credential's last
    counter earlier in the chain; a credential not in it has signed nothing before."""
    malformed = "signature-malformed"
    raw = _decoded(signature)  # 1
    outer = _Bytes(raw)
    try:  # 2
        if outer.take(6) != b"SSHSIG":
            raise Refused(malformed, "not an SSHSIG")
        version = outer.uint32()
    except _Short:
        raise Refused(malformed, "not an SSHSIG") from None
    if version != 1:  # 3
        raise Refused("sshsig-version", f"version {version}")
    try:  # 4
        public, namespace, reserved, hash_algorithm, inner = (outer.string() for _ in range(5))
        outer.done()
    except _Short:
        raise Refused(malformed, "the SSHSIG's five strings") from None

    key = _Bytes(public)
    try:  # 5
        key_type = key.string()
    except _Short:
        raise Refused(malformed, "the public key's type") from None
    if key_type not in (ED25519, ECDSA):
        cause = "key-type-not-allowed" if key_type.startswith(b"sk-") else "not-a-security-key"
        raise Refused(cause, key_type.decode("ascii", "replace"))
    try:  # 6
        if key_type == ED25519:
            point = key.string()
            if len(point) != 32:
                raise _Short
        else:
            if key.string() != b"nistp256":
                raise _Short
            point = key.string()
            if len(point) != 65 or point[0] != 4:
                raise _Short
        application = key.string()
        key.done()
    except _Short:
        raise Refused(malformed, "the public key's layout") from None

    enrolled = next((c for c in authorities.credentials if c.blob == public), None)
    if enrolled is None:  # 7
        raise Refused("key-not-enrolled")
    if enrolled.role != role:  # 8
        raise Refused("key-wrong-role", f"{enrolled.id} is a {enrolled.role} key")
    if application != authorities.application:  # 9
        raise Refused("wrong-application", application.decode("ascii", "replace"))
    if namespace != NAMESPACE:  # 10
        raise Refused("wrong-namespace", namespace.decode("ascii", "replace"))
    if reserved:  # 11
        raise Refused("reserved-not-empty")
    if hash_algorithm != HASH_ALGORITHM:  # 12
        raise Refused("hash-not-sha512", hash_algorithm.decode("ascii", "replace"))

    blob = _Bytes(inner)
    try:  # 13
        if blob.string() != key_type:
            raise _Short
        body = blob.string()
        if key_type == ED25519:
            if len(body) != 64:
                raise _Short
            r = s = 0
        else:
            pair = _Bytes(body)
            r, s = _mpint(pair.string()), _mpint(pair.string())
            pair.done()
        flags = blob.byte()
        counter = blob.uint32()
        blob.done()
    except _Short:
        raise Refused(malformed, "the signature's layout") from None

    if not flags & USER_PRESENT:  # 14
        raise Refused("no-user-presence", f"flags {flags:#04x}")
    if not flags & USER_VERIFIED:  # 15
        raise Refused("no-user-verification", f"flags {flags:#04x}")
    if flags & BACKUP:  # 16
        raise Refused("backed-up-credential", f"flags {flags:#04x}")
    if flags != FLAGS:  # 17
        raise Refused("flag-not-allowed", f"flags {flags:#04x}")
    if key_type == ECDSA and s > P256_ORDER // 2:  # 18
        raise Refused("high-s")

    signed = authenticated(application, flags, counter, signed_data(message))
    try:  # 19
        if key_type == ED25519:
            ed25519.Ed25519PublicKey.from_public_bytes(point).verify(body, signed)
        else:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point).verify(
                encode_dss_signature(r, s), signed, ec.ECDSA(hashes.SHA256())
            )
    except (InvalidSignature, ValueError):
        raise Refused("signature-invalid") from None

    last = counters.get(enrolled.id)
    if last is not None and (counter or last) and counter <= last:  # 20
        raise Refused("counter-not-risen", f"{counter} after {last}")
    return Counted(enrolled.id, counter)
