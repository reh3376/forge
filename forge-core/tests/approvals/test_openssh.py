"""OpenSSH verifies every signature that counts (FB-485; law AL-5's independent half).

The test signer makes signatures as an authenticator does; this holds them to an
implementation Forge did not write. Each signature of the vectors that counts, and each
signature on a manifest of a chain that is taken, is given to ``ssh-keygen -Y verify`` with an
allowed-signers file naming its key and the namespace ``forge-approval``. OpenSSH accepts more
than Forge does (the definition's §8), so only this direction is held.

``ssh-keygen`` is part of OpenSSH's client, on every runner CI uses. Where it is not installed
the test is skipped with that reason, unless ``FORGE_TEST_OPENSSH_REQUIRED`` says it must run,
as CI does.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import textwrap
from typing import TYPE_CHECKING, Any

import pytest
from tests import approval_vectors as generator

from forge_core import approvals

if TYPE_CHECKING:
    from pathlib import Path

DOCUMENT = json.loads(generator.VECTORS.read_text(encoding="ascii"))
SSH_KEYGEN = shutil.which("ssh-keygen")
REQUIRED = os.getenv("FORGE_TEST_OPENSSH_REQUIRED", "").strip().lower() in {"1", "true", "yes"}

if SSH_KEYGEN is None and not REQUIRED:
    pytest.skip(
        "ssh-keygen is not installed: OpenSSH's check of the vectors that count is not run",
        allow_module_level=True,
    )


def lines_of_keys() -> dict[str, str]:
    given = DOCUMENT["authorities"]
    return {k["id"]: k["public_key"] for k in (*given["root_keys"], *given["release_keys"])}


def armoured(signature: str) -> str:
    return (
        "-----BEGIN SSH SIGNATURE-----\n"
        + "\n".join(textwrap.wrap(signature, 70))
        + "\n-----END SSH SIGNATURE-----\n"
    )


def openssh_verifies(
    signature: str, message: bytes, key_line: str, folder: Path
) -> subprocess.CompletedProcess[str]:
    assert SSH_KEYGEN is not None, (
        "FORGE_TEST_OPENSSH_REQUIRED is set and ssh-keygen is not installed"
    )
    (folder / "allowed").write_text(
        f'signer namespaces="forge-approval" {key_line}\n', encoding="ascii"
    )
    (folder / "message.sig").write_text(armoured(signature), encoding="ascii")
    environment = {k: v for k, v in os.environ.items() if k != "SSH_AUTH_SOCK"}
    return subprocess.run(
        [
            SSH_KEYGEN,
            "-Y",
            "verify",
            "-f",
            str(folder / "allowed"),
            "-I",
            "signer",
            "-n",
            "forge-approval",
            "-s",
            str(folder / "message.sig"),
        ],
        input=message.decode("latin-1"),
        capture_output=True,
        text=True,
        encoding="latin-1",
        env=environment,
        check=False,
        timeout=30,
    )


def counting_signatures() -> list[tuple[str, str, bytes, str]]:
    """(name, signature, message, key line) for every signature in the vectors that counts."""
    keys = lines_of_keys()
    found = [
        (
            row["name"],
            row["signature"],
            base64.b64decode(row["message"]),
            keys[row["expect"]["credential"]],
        )
        for row in DOCUMENT["signatures"]
        if "credential" in row["expect"]
    ]
    for row in DOCUMENT["chains"]:
        if "cause" in row["expect"]:
            continue
        for number, encoded in enumerate(row["manifests"], start=1):
            manifest = approvals.read_manifest(base64.b64decode(encoded))
            for index, signature in enumerate(manifest.signatures):
                key = next(
                    line
                    for line in keys.values()
                    if base64.b64decode(line.split()[1]) in base64.b64decode(signature)
                )
                found.append(
                    (
                        f"{row['name']}, manifest {number}, signature {index + 1}",
                        signature,
                        manifest.signed,
                        key,
                    )
                )
    return found


@pytest.mark.parametrize("case", counting_signatures(), ids=lambda case: case[0])
def test_openssh_verifies_every_signature_that_counts(
    case: tuple[str, str, bytes, str], tmp_path: Path
) -> None:
    _, signature, message, key = case
    done = openssh_verifies(signature, message, key, tmp_path)
    assert done.returncode == 0, done.stderr
    assert 'Good "forge-approval" signature' in done.stdout + done.stderr


def test_openssh_refuses_a_changed_message(tmp_path: Path) -> None:
    """So a pass above is OpenSSH's judgement, not a check that cannot fail."""
    name, signature, message, key = counting_signatures()[0]
    done = openssh_verifies(signature, message + b"x", key, tmp_path)
    assert done.returncode != 0, name


def test_the_cases_are_the_ones_expected() -> None:
    names: list[Any] = [case[0] for case in counting_signatures()]
    assert len(names) == len(set(names)) and len(names) >= 10
