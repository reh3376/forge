"""What is shown of a module's session: its label, never its id (FB-459).

A session id is the only proof of a session on a link without certificates (FB-292): whoever
holds it can send records as the module, say its goodbye and register in its place. It never
leaves the link between a module and its hub. Everything that shows a session (a module's
status, the hub's ``/v1/info``, its ingest statistics and ingest log, its session events, the
write-back callbacks, and every log line) shows its label: the first 12 hex characters of the
SHA-256 of the id. A label proves nothing: the id is 256 random bits, so the label cannot be
turned back into it, and no call accepts a label. It lets an operator match a module's status
with the hub's, since the module's link and the hub label a session with this one function.
"""

from __future__ import annotations

import hashlib
import re

#: How many hex characters of the digest a label keeps.
LABEL_LENGTH = 12
_LABEL = re.compile(f"[0-9a-f]{{{LABEL_LENGTH}}}")


def label(session_id: str) -> str:
    """The label of the session ``session_id``: what is shown of it."""
    return hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()[:LABEL_LENGTH]


def is_label(value: object) -> bool:
    """Whether ``value`` has the form of a label (12 lower-case hex characters). A session id
    the hub gives (43 url-safe characters) never has it."""
    return isinstance(value, str) and _LABEL.fullmatch(value) is not None
