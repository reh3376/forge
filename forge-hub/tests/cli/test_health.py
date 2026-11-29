"""`forge health` says healthy only when the hub reports every component ok (FB-362).

It used to print "[OK] Forge is healthy" for any answer with status 200, and the hub answers
200 whatever its components say.
"""

from __future__ import annotations

import httpx
import pytest
from typer.testing import CliRunner

from forge_hub.cli.main import app

SEVEN = ("kafka", "neo4j", "object-store", "postgres", "rabbitmq", "redis", "timescaledb")


def report(status: str = "healthy", **not_ok: str) -> dict:
    components = {
        name: {"status": "ok", "latency_ms": 4.2, "message": "connected"} for name in SEVEN
    }
    for name, message in not_ok.items():
        components[name] = {"status": "unreachable", "latency_ms": 3000.0, "message": message}
    return {"status": status, "uptime_seconds": 12.0, "components": components}


class Answer:
    def __init__(self, body: object, status_code: int = 200) -> None:
        self._body, self.status_code = body, status_code

    def json(self) -> object:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def asked(monkeypatch: pytest.MonkeyPatch, answer: Answer | Exception):
    def get(url: str, **_: object) -> Answer:
        assert url == "http://hub.plant-a:8000/v1/health"
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx, "get", get)
    return CliRunner().invoke(app, ["health", "--url", "http://hub.plant-a:8000"])


def test_every_component_ok_is_healthy(monkeypatch: pytest.MonkeyPatch) -> None:
    result = asked(monkeypatch, Answer(report()))
    assert result.exit_code == 0, result.output
    assert "[OK] Forge is healthy at http://hub.plant-a:8000: 7 of 7 components ok" in result.output
    for name in SEVEN:
        assert f"  {name}" in result.output


def test_a_component_the_hub_cannot_reach_is_not_health(monkeypatch: pytest.MonkeyPatch) -> None:
    result = asked(monkeypatch, Answer(report("degraded", kafka="Timeout after 3.0s")))
    assert result.exit_code == 1
    assert "[FAIL] Forge is degraded at http://hub.plant-a:8000: not ok: kafka" in result.output
    assert "unreachable" in result.output and "Timeout after 3.0s" in result.output
    assert "[OK]" not in result.output


def test_the_hubs_word_and_the_components_must_agree(monkeypatch: pytest.MonkeyPatch) -> None:
    # "healthy" with a component that is not ok is not taken on the hub's word
    result = asked(monkeypatch, Answer(report("healthy", redis="connection refused")))
    assert result.exit_code == 1 and "not ok: redis" in result.output
    # and a hub that reports nothing has proved nothing
    result = asked(monkeypatch, Answer({"status": "healthy", "components": {}}))
    assert result.exit_code == 1 and "no component was reported" in result.output


@pytest.mark.parametrize(
    "answer",
    [
        Answer(report(), status_code=503),
        Answer({"status": "healthy"}),
        Answer({"status": "healthy", "components": {"redis": "ok"}}),
        Answer(["not", "a", "report"]),
        Answer(ValueError("not json")),
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("the hub did not answer"),
    ],
    ids=[
        "503",
        "no components",
        "component not a mapping",
        "a list",
        "not json",
        "refused",
        "timeout",
    ],
)
def test_anything_else_is_an_error_and_never_ok(monkeypatch: pytest.MonkeyPatch, answer) -> None:
    result = asked(monkeypatch, answer)
    assert result.exit_code == 1, result.output
    assert "[ERROR]" in result.output and "[OK]" not in result.output
