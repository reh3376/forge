"""When the hub refused forge-ot at its mount, the line's check names the cause and the refusal
(FB-164; the review of 468c8ba1, finding 20).

A refused module's entry in ``/v1/info`` has ``admitted``, ``cause``, ``refusal`` and
``instance_id``, and no ``hub_link``: before, the check read the missing ``hub_link`` as "the hub
hosts no forge-ot", which sent an operator looking for a missing module instead of its refusal.
"""

from __future__ import annotations

from typing import Any

import line_check

REFUSED = {
    "ot_module": {
        "admitted": False,
        "cause": "release-not-held",
        "instance_id": "ot-1",
        "refusal": "release-not-held: no contract release the module offers is one this hub holds",
        "started": None,
    }
}


def _answers(info: dict[str, Any]):
    def get(path: str, default: Any = None) -> Any:
        return info if path == "/v1/info" else default

    return get


def test_a_refused_forge_ot_is_named_with_its_cause_and_refusal() -> None:
    (said,) = line_check.link_differences(_answers(REFUSED)).found
    assert "the hub refused forge-ot at its mount (release-not-held, instance ot-1)" in said
    assert "no contract release the module offers is one this hub holds" in said
    assert "hosts no forge-ot" not in said


def test_a_hub_without_forge_ot_still_says_so() -> None:
    (said,) = line_check.link_differences(_answers({"ot_module": None})).found
    assert said == "forge-ot's link is absent: the hub hosts no forge-ot"
