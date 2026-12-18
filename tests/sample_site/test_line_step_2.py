"""Step 2 of the line on the real parts, in one process (FB-373, A-23).

The hub's app runs its link server on a free port and hosts forge-ot against the simulated
machine. forge-ot registers with the hub over the link, as every module does, and each record
it builds goes up through it. The line's check then compares the two ends, and what arrived
with what the machine's schedule says happened. The machine is put at a chosen point of its
day, so both of the schedule's claims are met: records arrive while parts are made, and none
arrive while nothing changes.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

import line_check
import pytest

from forge_core.link.grpc_channel import GrpcChannel
from forge_hub.link.hub_ingest import HubIngestServicer
from tests.sample_site.conftest import Running, briefly, over
from tests.tls import self_signed


def _soon(seconds: float) -> None:
    time.sleep(min(seconds, 4.0) if seconds > 2 else 0.3)


EXECUTE, MAINTENANCE = 20, 425  # seconds into the machine's day: making parts; stopped, unplanned


def test_records_reach_the_hub_while_the_machine_makes_parts(hosted, site_at) -> None:
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        assert line_check.stage_1(over(hub), site=site, wait=30).startswith("stage 1 holds")
        said = line_check.stage_2(over(hub), site=site, wait=30, window=4, sleep=_soon)
        assert said.startswith("stage 2 holds: forge-ot's records reach the hub over its link")
        assert "none refused" in said and "while the machine made" in said

        link = hub.get("/v1/info").json()["ot_module"]["hub_link"]
        assert (link["state"], link["registrations"], link["failures"]) == ("linked", 1, 0)
        assert link["sent"] >= 6 and link["dropped_full"] == 0
        (session,) = hub.get("/v1/ingest/stats").json()["grpc"]["sessions"]
        assert (session["adapter_id"], session["state"], session["clock_state"]) == (
            "forge-ot",
            "HEALTHY",
            "OK",
        )
        # the two ends name the session by its label, the same at both: its id is shown at
        # neither (FB-459)
        assert session["session"] == link["session"] and "session_id" not in link
        assert session["stats"]["rejected"] == 0 and session["stats"]["accepted"] >= 6


def test_no_record_arrives_while_nothing_changes_on_the_machine(hosted, site_at) -> None:
    site = site_at(MAINTENANCE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        said = line_check.stage_2(over(hub), site=site, wait=30, window=4, sleep=_soon)
        assert "0 arrived in" in said and said.endswith("while the machine changed nothing")


def test_records_that_stop_arriving_are_caught(hosted, site_at) -> None:
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        line_check.stage_1(over(hub), site=site, wait=30)
        assert _linked(hub, sent=6)["sent"] >= 6  # the six first values reached the hub
        hub.app.state.ot_module.adapter.send_records_to(None)  # forge-ot keeps its records
        with pytest.raises(line_check.LineBroken, match="and no record arrived at the hub"):
            line_check.stage_2(over(hub), site=site, wait=30, window=4, sleep=_soon)


def test_with_the_hubs_link_server_off_the_check_says_why(hosted, site_at) -> None:
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site) as hub:
        with pytest.raises(line_check.LineBroken) as caught:
            line_check.stage_2(over(hub), site=site, wait=1.5, sleep=briefly)
        assert "forge-ot's link is not linked: the hub gave no link address" in str(caught.value)


# ---- the hosted wiring: what the adversarial review of 2026-11-30 found --------------------------

NO_MACHINE = "opc.tcp://127.0.0.1:9/forge/sample-site"  # nothing listens; the link needs none


def _hub_link(hub) -> dict[str, Any]:
    return hub.get("/v1/info").json()["ot_module"]["hub_link"]


def _linked(hub, *, sent: int = 0) -> dict[str, Any]:
    """The module's link once it is linked and has sent ``sent`` records. A controller's
    values wait for the next reading of its clock (FB-389), so the first ones go about a
    second after the module connects, not at once."""
    for _ in range(100):
        link = _hub_link(hub)
        if link["state"] == "linked" and int(link.get("sent") or 0) >= sent:
            break
        time.sleep(0.05)
    return _hub_link(hub)


def test_a_setting_for_another_connection_does_not_touch_the_modules_link(
    hosted, tmp_path, monkeypatch
) -> None:
    """FORGE_SPOKE_TLS_* are the hub's settings for calling modules back. The hosted
    module's own link once read them, and a plaintext hub was then dialled with TLS."""
    certificate, _ = self_signed(tmp_path)
    monkeypatch.setenv("FORGE_SPOKE_TLS_CA", str(certificate))
    with hosted(NO_MACHINE, link=True) as hub:
        assert _linked(hub)["state"] == "linked"


def test_a_hub_whose_link_is_tls_leaves_the_hosted_module_not_linked_and_says_why(
    hosted, tmp_path, monkeypatch
) -> None:
    certificate, key = self_signed(tmp_path)
    monkeypatch.setenv("FORGE_GRPC_TLS_CERT", str(certificate))
    monkeypatch.setenv("FORGE_GRPC_TLS_KEY", str(key))
    monkeypatch.setenv("FORGE_GRPC_TLS_REQUIRE_CLIENT_CERT", "false")
    with hosted(NO_MACHINE, link=True) as hub:
        link = _hub_link(hub)
        assert link["state"] == "not linked"
        assert "the hub's link server uses TLS" in link["cause"] and "FB-385" in link["cause"]
        assert hub.get("/v1/info").json()["ot_module"]["started"] is True


def test_a_link_that_cannot_be_made_stops_neither_the_module_nor_the_hub(
    hosted, monkeypatch
) -> None:
    async def no_channel(self) -> None:
        raise OSError("no channel could be opened")

    monkeypatch.setattr(GrpcChannel, "connect", no_channel)
    with hosted(NO_MACHINE, link=True) as hub:
        module = hub.get("/v1/info").json()["ot_module"]
        assert module["started"] is True and module["adapter_state"] == "HEALTHY"
        assert module["hub_link"] == {
            "state": "not linked",
            "cause": "the link could not be made: OSError: no channel could be opened",
        }


def test_records_built_while_the_module_stops_are_all_offered(hosted, site_at, monkeypatch) -> None:
    """The module stops building before its link closes. It once cut the hand-over first,
    and what was built while the hub answered the goodbye was counted nowhere."""
    goodbye = HubIngestServicer.stop

    async def slow_goodbye(self, *args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(1.0)  # as a hub that flushes the session to a database would be
        return await goodbye(self, *args, **kwargs)

    monkeypatch.setattr(HubIngestServicer, "stop", slow_goodbye)
    site = site_at(EXECUTE)
    with Running(site=site) as machine, hosted(machine.endpoint, site=site, link=True) as hub:
        assert _linked(hub, sent=6)["sent"] >= 6
        host = hub.app.state.ot_module
    link = host.link.status()
    built = host.adapter._records_collected
    assert built == link["offered"], f"{built} records built and {link['offered']} offered"
    assert link["sent"] + link["waiting"] + link["dropped_full"] == link["offered"]


# ---- what the check makes of the two ends of the link, without a hub -----------------------------


def _ends(link: dict[str, Any] | None = None, hub_end: Any = None, **later: Any):
    """A hub that answers with these two ends; ``later`` changes the link's second answer."""
    base = {
        "state": "linked",
        "session": "s",
        "sent": 40,
        "session_sent": 40,
        "sending": 0,
        "waiting": 0,
        "dropped_full": 0,
        "failures": 0,
        "last_failure": None,
    }
    first = base | (link or {})
    second = first | later
    hub_session = {
        "adapter_id": "forge-ot",
        "session": "s",
        "records_received": 40,
        "clock_state": "OK",
        "last_error": None,
        "parse_rejected": 0,
        "stats": {"rejected": 0, "failed": 0},
    } | (hub_end or {})
    looks = iter([first, second])

    def get(path: str, query: dict[str, str]) -> Any:
        if path == "/v1/info":
            return {"ot_module": {"hub_link": next(looks)}}
        return {"grpc": {"sessions": [hub_session] if hub_end is not False else []}}

    return get


def test_two_ends_that_agree_differ_in_nothing() -> None:
    look = line_check.link_differences(_ends())
    assert (look.found, look.received, look.session) == ((), 40, "s")
    # a batch of five on its way: the hub may already hold it
    assert (
        line_check.link_differences(_ends(hub_end={"records_received": 45}, sending=5)).found == ()
    )
    assert (
        line_check.link_differences(_ends(hub_end={"records_received": 45}, session_sent=45)).found
        == ()
    )


def test_a_link_that_registered_again_is_compared_on_its_new_session() -> None:
    """Seventeen sent over the link's life, three of them on the session it holds now."""
    look = line_check.link_differences(
        _ends(link={"sent": 17, "session_sent": 3}, hub_end={"records_received": 3})
    )
    assert look.found == () and look.received == 3


DISAGREE = [
    (
        _ends(link={"state": "refused", "last_failure": "CLOCK_UNMEASURED: refused"}),
        "is refused: CLOCK_UNMEASURED",
    ),
    (_ends(hub_end=False), "the hub has no session for forge-ot's link"),
    (_ends(session="another"), "registered again while it was looked at"),
    (_ends(hub_end={"records_received": 12}), "the hub received 12; forge-ot had sent 40"),
    (_ends(hub_end={"records_received": 41}), "the hub received 41; forge-ot had sent 40"),
    (
        _ends(hub_end={"records_received": 450}, link={"session_sent": 400, "failures": 1}),
        "the hub received 450",
    ),
    (
        _ends(link={"sent": 3, "session_sent": 3}, hub_end={"records_received": 3}),
        "each of the six signals sends one",
    ),
    (
        _ends(hub_end={"stats": {"rejected": 2, "failed": 0}}),
        "did not take every record: {'rejected': 2}",
    ),
    (_ends(hub_end={"parse_rejected": 1}), "'parse_rejected': 1"),
    (_ends(hub_end={"clock_state": "REFUSED"}), "holds forge-ot's clock as REFUSED"),
    (_ends(hub_end={"last_error": "boom"}), "last error for the session: boom"),
    (_ends(dropped_full=7), "dropped 7 records for want of room"),
    (_ends(withheld=3), "withheld 3 records its agreement could not carry"),
    (_ends(link={"waiting": 4000}), "4000 records wait on forge-ot's link"),
]


@pytest.mark.parametrize(("ends", "said"), DISAGREE, ids=[said[:36] for _, said in DISAGREE])
def test_two_ends_that_disagree_are_told_apart(ends, said: str) -> None:
    found = line_check.link_differences(ends).found
    assert any(said in line for line in found), found


def _a_window(first: dict[str, Any], second: dict[str, Any], received: tuple[int, int]):
    """A hub whose answers change between the window's two looks."""
    looks = {"n": 0}
    base = {
        "state": "linked",
        "session": "s",
        "sent": 1000,
        "session_sent": 1000,
        "sending": 0,
        "waiting": 0,
        "dropped_full": 0,
        "failures": 0,
        "last_failure": None,
    }

    def get(path: str, query: dict[str, str]) -> Any:
        late = looks["n"] >= 2  # the first look reads the link twice
        if path == "/v1/info":
            looks["n"] += 1
            return {"ot_module": {"hub_link": base | (second if late else first)}}
        session = {
            "adapter_id": "forge-ot",
            "session": (second if late else first).get("session", "s"),
            "records_received": received[1] if late else received[0],
            "clock_state": "OK",
            "stats": {},
        }
        return {"grpc": {"sessions": [session]}}

    return get


def _never(_: float) -> None:
    return None


def test_a_link_that_keeps_failing_fails_the_stage_though_a_record_arrived() -> None:
    hub = _a_window(
        {},
        {"sent": 1001, "session_sent": 1001, "failures": 37, "last_failure": "UNAVAILABLE"},
        (1000, 1001),
    )
    with pytest.raises(line_check.LineBroken, match=r"failed 37 time\(s\) in .*UNAVAILABLE"):
        line_check.stage_2(hub, wait=5, window=0, sleep=_never)


def test_the_check_runs_its_stages_in_order() -> None:
    assert (
        line_check.stage_1,
        line_check.stage_2,
        line_check.stage_3,
        line_check.stage_7,
    ) == line_check.STAGES
    assert datetime.now(UTC).tzinfo is UTC
