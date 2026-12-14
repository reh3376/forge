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


def test_status_says_where_a_clock_judgement_came_from_and_whether_it_is_kept(
    monkeypatch,
) -> None:
    """FB-460: a refusal the hub read from its store at its start, and a change not kept."""
    import httpx

    gate = {
        "since": "2026-12-14T08:00:00+00:00",
        "tolerance_class": "it-lan",
        "tolerance_seconds": 0.01,
        "restored": True,
        "kept": True,
    }

    class _Refused(_Response):
        def json(self) -> dict:
            return {
                "state": "DEGRADED",
                "clock_state": "CLOCK_OUT_OF_TOLERANCE",
                "clock_gate": gate,
            }

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Refused())
    result = CliRunner().invoke(app, ["adapter", "status", "forge-wms"])
    assert result.exit_code == 0, result.output
    assert (
        "Clock:            CLOCK_OUT_OF_TOLERANCE since 2026-12-14T08:00:00+00:00" in result.output
    )
    assert "Clock Judgement:  from the hub's store at its start; kept" in result.output
    gate.update(restored=False, kept=False)
    result = CliRunner().invoke(app, ["adapter", "status", "forge-wms"])
    assert "Clock Judgement:  not kept yet: kept when the hub's store answers" in result.output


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
                "instance_id": "forge-mes-1",
                "at": "2026-12-10T12:00:00+00:00",
            }
        },
        # every refusal kept, by module and instance (FB-164, finding 13 of the review)
        "by_instance": {
            "forge-mes": {
                "forge-mes-1": {
                    "refusals": {"module-spec-not-approved": 2},
                    "last": {
                        "cause": "module-spec-not-approved",
                        "detail": "the module spec (FMTS) forge-mes.fmts.json is 'pending_review'",
                        "door": "grpc-register",
                        "instance_id": "forge-mes-1",
                        "at": "2026-12-10T12:00:00+00:00",
                    },
                },
                "": {
                    "refusals": {"module-spec-not-approved": 1},
                    "last": {
                        "cause": "module-spec-not-approved",
                        "detail": "the module spec (FMTS) forge-mes.fmts.json is 'pending_review'",
                        "door": "grpc-register",
                        "instance_id": None,
                        "at": "2026-12-10T11:00:00+00:00",
                    },
                },
            }
        },
        "modules_not_kept": 7,
        "modules_kept_at_most": 1000,
        "kept": "in this hub's memory: it starts again with the hub",
        "admitted": ["forge-ot"],
        # the contract releases the hub holds and each it does not, and each agreement (FB-164)
        "releases": {
            "held": [{"name": "1.0.0", "hash": "a" * 64}],
            "not_held": [
                {"folder": "1.1.0", "fault": "not-approved", "message": "awaits the owner"}
            ],
        },
        "agreements": {
            "forge-ot": {
                "release": "1.0.0",
                "release_hash": "a" * 64,
                "kind": "ot",
                "instance_id": "forge-ot-1",
            }
        },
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
    assert (
        "forge-mes (instance forge-mes-1): module-spec-not-approved=2; last "
        "module-spec-not-approved at grpc-register" in result.output
    )
    assert "forge-mes (instance not presented): module-spec-not-approved=1" in result.output
    assert "and 7 module instances refused longest ago, no longer kept" in result.output
    assert "Admitted:   forge-ot" in result.output and "not signed yet" in result.output
    assert f"Releases:   1.0.0 ({'a' * 12})" in result.output
    assert "not held: 1.1.0: not-approved: awaits the owner" in result.output
    assert "forge-ot: instance forge-ot-1, kind ot, release 1.0.0" in result.output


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
