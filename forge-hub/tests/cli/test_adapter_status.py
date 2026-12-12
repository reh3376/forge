"""`forge adapter status` shows a refusal with its cause (never silent, FB-088), and
`forge adapter admission` what the hub refused to admit, by cause and module (D-18, FB-256)."""

from __future__ import annotations

from typer.testing import CliRunner

from forge_hub.cli.main import app

HEALTH = {
    "state": "DEGRADED",
    "last_check": "2026-11-13T12:00:00Z",
    "records_collected": 41,
    "records_failed": 2,
    "uptime_seconds": 90.0,
    "error_message": "forge-wms: a value on tag wms.barrel.fill arrived without a source timestamp",
    "refusals": {"source_stamp_missing": 2},
    "last_refusal": "forge-wms: a value on tag wms.barrel.fill arrived without a source timestamp",
}


class _Response:
    status_code = 200

    def json(self) -> dict:
        return HEALTH


def test_status_prints_the_refusals_and_their_cause(monkeypatch) -> None:
    import httpx

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Response())
    result = CliRunner().invoke(app, ["adapter", "status", "forge-wms"])
    assert result.exit_code == 0, result.output
    assert "State:            DEGRADED" in result.output
    assert "Records Failed:   2" in result.output
    assert "Refused:          source_stamp_missing=2" in result.output
    assert "Last Refusal:     forge-wms: a value on tag wms.barrel.fill" in result.output
    assert "Error:            forge-wms" in result.output


def test_status_stays_quiet_when_nothing_was_refused(monkeypatch) -> None:
    import httpx

    class _Healthy(_Response):
        def json(self) -> dict:
            return {
                "state": "HEALTHY",
                "records_collected": 1,
                "records_failed": 0,
                "uptime_seconds": 1,
            }

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Healthy())
    result = CliRunner().invoke(app, ["adapter", "status", "forge-wms"])
    assert result.exit_code == 0, result.output
    assert "Refused:" not in result.output and "Error:" not in result.output


INFO = {
    "admission": {
        "specs": {"specs": "the specs this hub carries", "approval": "approved"},
        "approvals": "approval is read from each spec's integrity block; it is not signed yet",
        "admissions_given": 1,
        "refusals": {"module-spec-not-approved": 3, "not-admitted": 1},
        "last_refusal": {
            "forge-mes": {
                "cause": "module-spec-not-approved",
                "detail": "the module spec (FMTS) forge-mes.fmts.json is 'pending_review'",
                "door": "grpc-register",
                "at": "2026-12-10T12:00:00+00:00",
            }
        },
        "kept": "in this hub's memory: it starts again with the hub",
        "admitted": ["forge-ot"],
    }
}


def test_admission_prints_the_refusals_by_cause_and_each_modules_last(monkeypatch) -> None:
    import httpx

    class _Info(_Response):
        def json(self) -> dict:
            return INFO

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Info())
    result = CliRunner().invoke(app, ["adapter", "admission"])
    assert result.exit_code == 0, result.output
    assert "Refused:    module-spec-not-approved=3, not-admitted=1" in result.output
    assert "forge-mes: module-spec-not-approved at grpc-register" in result.output
    assert "Admitted:   forge-ot" in result.output and "not signed yet" in result.output


def test_list_marks_a_module_not_admitted_since_the_hub_started(monkeypatch) -> None:
    import httpx

    class _Listed(_Response):
        def json(self) -> list:
            return [
                {"adapter_id": "forge-ot", "name": "OT", "state": "HEALTHY", "admitted": True},
                {"adapter_id": "forge-mes", "name": "MES", "state": "DEGRADED", "admitted": False},
            ]

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Listed())
    result = CliRunner().invoke(app, ["adapter", "list"])
    assert result.exit_code == 0, result.output
    assert "[HEALTHY] forge-ot — OT\n" in result.output
    assert "[DEGRADED] forge-mes — MES (not admitted since the hub started)" in result.output
