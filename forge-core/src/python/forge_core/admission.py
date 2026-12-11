"""Why a hub refuses to admit a module, and what the module does about each refusal.

A hub admits a module only on approved specs, with the manifest held to them, and every door
a module or its data comes by goes through that one decision (D-18,
``docs/decisions/approved-spec-register.md`` §5 to §9 and §12; FB-256). The decision is the
hub's (``forge_hub.admission``). What it names when it refuses is shared by both ends of the
link, so it lives here, in the foundation every hub and module is built from:

* :data:`CAUSES` are the entries of the governed list ``admission-refusals``
  (``forge-core/contract/lists/admission-refusals.list.json``), in its order, which is the
  order of the decision: the first step that fails names the cause.
* :data:`REACTIONS` says what a module does on each: ``stop`` (it stops and waits for an
  operator, and does not retry: D-15 Q-13, D-18 AD-8) or ``register`` (it registers first).

A test holds both equal to the list. Nothing reads the list at run time: a module's link must
not depend on a file being present to know that it has to stop.

A manifest that declares no time governance is refused under ``time-governance-missing``,
which stops the module like every spec cause (D-18 AD-8): until FB-256 the hub named it
``time_governance_missing`` and the module retried for ever.
"""

from __future__ import annotations

#: The module stops and waits for an operator; it does not retry.
STOP = "stop"
#: The module registers first, and is admitted or refused there.
REGISTER = "register"

NO_FACTS_SPEC = "no-facts-spec"
FACTS_SPEC_UNREADABLE = "facts-spec-unreadable"
FACTS_SPEC_HASH_MISMATCH = "facts-spec-hash-mismatch"
FACTS_SPEC_NOT_APPROVED = "facts-spec-not-approved"
NO_MODULE_SPEC = "no-module-spec"
MODULE_SPEC_UNREADABLE = "module-spec-unreadable"
MODULE_SPEC_HASH_MISMATCH = "module-spec-hash-mismatch"
MODULE_SPEC_NOT_APPROVED = "module-spec-not-approved"
MANIFEST_DOES_NOT_MATCH = "manifest-does-not-match"
TIME_GOVERNANCE_MISSING = "time-governance-missing"
CAPABILITY_NOT_GRANTED = "capability-not-granted"
NOT_ADMITTED = "not-admitted"

#: Each cause and what a module does when a hub refuses it under that cause, in the list's order.
REACTIONS: dict[str, str] = {
    NO_FACTS_SPEC: STOP,
    FACTS_SPEC_UNREADABLE: STOP,
    FACTS_SPEC_HASH_MISMATCH: STOP,
    FACTS_SPEC_NOT_APPROVED: STOP,
    NO_MODULE_SPEC: STOP,
    MODULE_SPEC_UNREADABLE: STOP,
    MODULE_SPEC_HASH_MISMATCH: STOP,
    MODULE_SPEC_NOT_APPROVED: STOP,
    MANIFEST_DOES_NOT_MATCH: STOP,
    TIME_GOVERNANCE_MISSING: STOP,
    CAPABILITY_NOT_GRANTED: STOP,
    NOT_ADMITTED: REGISTER,
}
#: The causes, in the governed list's order.
CAUSES: tuple[str, ...] = tuple(REACTIONS)


def stops(cause: str | None) -> bool:
    """True when a refusal under ``cause`` means the module stops and waits for an operator."""
    return cause is not None and REACTIONS.get(cause) == STOP
