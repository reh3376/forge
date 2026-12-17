"""The module's side of the agreement at Register (FB-164; the review of 468c8ba1).

* **The reaction the hub's answer carries is a value from outside** (finding 1): it is coerced
  once, where the answer is read (``SpokeClient.register``), to a reaction of the governed list
  ``admission-refusals`` as ``forge_core.admission`` holds it. None told: the link's own table
  for the cause. Any other value: the link stops and waits for an operator (fail closed), says
  so, and shows on its status the reaction as told (cut short) and the reaction acted on.
* **An agreement is made at each Register** (finding 3): after a refusal the status shows none.
* **The offer** (finding 2): a module offers the highest :data:`MAX_OFFERED` releases of its
  major it holds, newest first, and a hub reads no more than that.

The real ``SpokeClient`` and ``ModuleLink`` over an in-process channel whose Register answers as
told; synthetic releases for the offer, since a thousand folders would prove nothing more.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest

from forge_core import admission, releases
from forge_core.agreement import (
    MAX_OFFERED,
    AgreementIncomplete,
    ModuleSpecs,
    Offer,
    presented,
    raw_presentation,
)
from forge_core.link.module_link import ModuleLink
from forge_core.link.spoke_client import SpokeClient, TransportChannel, reaction_of

if TYPE_CHECKING:
    from forge_core.models.adapter import AdapterManifest

CAUSE = "release-not-held"


class Told(TransportChannel):
    """A hub whose Register answers each time with the next answer it is given."""

    def __init__(self, *answers: dict[str, Any]) -> None:
        self.metadata = []
        self.answers = list(answers)
        self.registers = 0

    async def send_unary(self, method: str, request: dict[str, Any]) -> dict[str, Any]:
        if method == "Register":
            self.registers += 1
            return self.answers[min(self.registers, len(self.answers)) - 1]
        return {"success": True, "message": "OK"}

    async def send_stream(self, method, records, *, metadata=None):
        return {"success": True}

    async def close(self) -> None:
        return None


AGREED = {"name": "1.0.0", "hash": "a" * 64}


class Presenting:
    """What the module presents; its values do not matter to a hub that answers as told, but for
    the release that hub agrees, which the module offered (FB-428: a module resolves the agreed
    release among what it offered)."""

    def offer(self) -> Offer:
        (release,) = _synthetic(1).held
        offered = releases.Release(**{**_fields_of(release), "hash": AGREED["hash"]})
        fields = {"releases": [offered.wire()], "kind": "management", "instance_id": "m-1"}
        return Offer(fields=fields, releases=(offered,))

    def wire(self) -> dict[str, Any]:
        return self.offer().fields


def _fields_of(release: releases.Release) -> dict[str, Any]:
    return {
        "name": release.name,
        "hash": release.hash,
        "package": release.package,
        "protos": release.protos,
        "lists": release.lists,
        "carries": release.carries,
        "by": releases._READER,
    }


def _refused(reaction: object, cause: str = CAUSE) -> dict[str, Any]:
    return {"accepted": False, "message": "told", "cause": cause, "reaction": reaction}


async def _run(channel: Told, manifest: AdapterManifest) -> dict[str, Any]:
    link = ModuleLink(
        manifest,
        channel,
        presenting=Presenting(),  # type: ignore[arg-type]
        retry_seconds=(0.01, 0.02),
        keepalive_seconds=5,
    )
    task = asyncio.create_task(link.run())
    await asyncio.sleep(0.2)
    status = {**link.status(), "ended": task.done()}
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return status


@pytest.mark.parametrize(
    ("told", "acted", "stops", "shown"),
    [
        ("stop", "stop", True, "stop"),
        ("register", "register", False, "register"),
        ("", "stop", True, None),  # none told: the list's own reaction for the cause, stop
        (None, "stop", True, None),
        ("STOP", "stop", True, "STOP"),  # not the list's: fail closed
        ("stop ", "stop", True, "stop "),
        ("retry", "stop", True, "retry"),
        ("x" * (1 << 20), "stop", True, None),  # shown cut short
    ],
)
async def test_the_told_reaction_is_coerced_once_and_an_unknown_one_stops(
    told: object, acted: str, stops: bool, shown: str | None, sample_manifest: AdapterManifest
) -> None:
    status = await _run(Told(_refused(told)), sample_manifest)
    assert status["waits_for_operator"] is stops and status["ended"] is stops
    assert status["reaction"] == acted
    if shown is not None:
        assert status["reaction_told"] == shown
    elif told:
        assert len(status["reaction_told"]) < 200 and "characters" in status["reaction_told"]
    else:
        assert status["reaction_told"] is None
    if told not in ("stop", "register", "", None):
        assert "does not know" in status["last_failure"]


async def test_no_reaction_told_and_a_cause_not_in_the_table_is_tried_again(
    sample_manifest: AdapterManifest,
) -> None:
    status = await _run(Told(_refused("", cause="a-new-cause")), sample_manifest)
    assert (status["waits_for_operator"], status["reaction"]) == (False, "retry")
    assert status["state"] == "refused" and not status["ended"]


def test_the_reactions_are_the_lists_as_the_code_holds_them() -> None:
    known = set(admission.REACTIONS.values())
    for value in known:
        assert reaction_of(value) == (value, value)
    assert reaction_of("") == (None, None) and reaction_of(None) == (None, None)
    assert reaction_of(7) == (admission.STOP, "7")


async def test_after_a_refusal_the_status_shows_no_agreement(
    sample_manifest: AdapterManifest,
) -> None:
    agreed = {"accepted": True, "session_id": "s-1", "agreed": AGREED}
    channel = Told(agreed, _refused("stop"))
    client = SpokeClient(channel=channel, presenting=Presenting())  # type: ignore[arg-type]
    await client.register(sample_manifest)
    assert client.agreed == agreed["agreed"]
    with pytest.raises(Exception, match="rejected"):
        await client.register(sample_manifest)
    assert client.agreed is None
    # and when the Register does not reach the hub at all, the agreement is gone too
    channel.answers = [agreed]
    channel.registers = 0
    await client.register(sample_manifest)

    async def unreachable(method: str, request: dict[str, Any]) -> dict[str, Any]:
        raise ConnectionError("the hub cannot be reached")

    channel.send_unary = unreachable  # type: ignore[method-assign]
    with pytest.raises(ConnectionError):
        await client.register(sample_manifest)
    assert client.agreed is None


# -- the offer ----------------------------------------------------------------------------------


def _synthetic(count: int) -> releases.Holding:
    """A holding of ``count`` releases of this major, built here as the reader builds them: the
    offer's cut is what is tested, not the reading of a thousand folders."""
    held = tuple(
        releases.Release(
            name=f"1.{index}.0",
            hash=f"{index:064x}",
            package=releases.PACKAGE,
            protos=(),
            lists=(),
            carries=(),
            by=releases._READER,
        )
        for index in range(count)
    )
    return releases.Holding(releases.SCHEMA_DIR.parent, held, ())


class Source:
    def __init__(self, holding: releases.Holding) -> None:
        self.holding = holding

    def hold(self) -> releases.Holding:
        return self.holding


SPECS = ModuleSpecs(facts_spec_hash="a" * 64, module_spec_hash="b" * 64, kind="management")


def test_a_module_offers_the_highest_of_its_releases_newest_first() -> None:
    assert MAX_OFFERED == 1024
    for count in (1, 65, MAX_OFFERED, MAX_OFFERED + 1, 2000):
        offered = raw_presentation(
            instance_id="m-1",
            specs=SPECS,
            releases=Source(_synthetic(count)),  # type: ignore[arg-type]
        )["releases"]
        assert len(offered) == min(count, MAX_OFFERED)
        assert offered[0]["name"] == f"1.{count - 1}.0"  # the newest first
        assert offered[-1]["name"] == f"1.{count - len(offered)}.0"  # the oldest left out
        fields = {"kind": "management", "instance_id": "m-1"}
        fields |= {"facts_spec_hash": "a" * 64, "module_spec_hash": "b" * 64}
        assert len(presented({**fields, "releases": offered}).releases) == len(offered)


def test_a_hub_reads_no_more_than_the_bound() -> None:
    offers = [{"name": f"1.{i}.0", "hash": f"{i:064x}"} for i in range(MAX_OFFERED + 1)]
    with pytest.raises(AgreementIncomplete, match=f"more than {MAX_OFFERED}"):
        presented(
            {
                "releases": offers,
                "kind": "management",
                "instance_id": "m-1",
                "facts_spec_hash": "a" * 64,
                "module_spec_hash": "b" * 64,
            }
        )
