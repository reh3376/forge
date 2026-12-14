"""The hub hosts the OT module in-process when FORGE_OT_CONTROL_CONFIG is set (FB-065)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from forge_hub.api.main import create_app
from forge_ot.control import ConfigError
from tests.contract_releases import releases_for_tests, tree_release

if TYPE_CHECKING:
    from pathlib import Path

SP = "WH/WHK01/Cooker01/TIT_2010/SP"


def write_config(tmp_path: Path) -> Path:
    path = tmp_path / "ot-control.json"
    path.write_text(
        json.dumps(
            {
                "site": "whk01",
                "mqtt": {"mode": "none"},
                "write_tags": [
                    {"tag_path": SP, "data_type": "FLOAT", "min_value": 0, "max_value": 212}
                ],
                "permissions": [{"area_pattern": "*", "tag_pattern": "*", "min_role": "ENGINEER"}],
                "recipes": [
                    {
                        "equipment_id": "Cooker01",
                        "area": "cooker",
                        "mappings": [{"parameter_name": "target_temp", "tag_path": SP}],
                    }
                ],
                "changeover_areas": [
                    {
                        "area": "cooker",
                        "equipment_id": "Cooker01",
                        "cooker_number": "1",
                        "cip_policy": "skip",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def write_tags(tmp_path: Path) -> Path:
    tags_dir = tmp_path / "tags"
    tags_dir.mkdir()
    (tags_dir / "cooker01.tags.json").write_text(
        json.dumps(
            [
                {
                    "tag_type": "standard",
                    "path": SP,
                    "data_type": "Float",
                    "opcua_node_id": "ns=2;s=TIT_2010.SP",
                    "connection_name": "WHK01",
                    "equipment_id": "Cooker01",
                    "area": "cooker",
                },
                {
                    "tag_type": "memory",
                    "path": "WH/WHK01/Cooker01/Note",
                    "data_type": "String",
                    "equipment_id": "Cooker01",
                    "area": "cooker",
                },
                # a tag that does not say where it belongs is refused, and the module says so
                {"tag_type": "memory", "path": "WH/WHK01/Cooker01/Stray", "data_type": "String"},
            ]
        ),
        encoding="utf-8",
    )
    return tags_dir


@pytest.fixture
def no_grpc(monkeypatch):
    monkeypatch.setenv("FORGE_GRPC_ENABLED", "false")
    monkeypatch.delenv("FORGE_OT_CONTROL_CONFIG", raising=False)
    monkeypatch.delenv("FORGE_OT_TAGS_DIR", raising=False)
    # the hosted module's instance (FB-164): a required setting, read with its others
    monkeypatch.setenv("FORGE_OT_INSTANCE_ID", "forge-ot-test-1")


def hub_app():
    """The hub app on the test run's approved copy of the tree's contract release."""
    return create_app(release_source=releases_for_tests())


def test_ot_module_is_mounted_started_and_stopped(tmp_path, monkeypatch, no_grpc) -> None:
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(write_config(tmp_path)))
    monkeypatch.setenv("FORGE_OT_TAGS_DIR", str(write_tags(tmp_path)))
    app = hub_app()
    host = app.state.ot_module
    assert host is not None and not host.started

    with TestClient(app) as client:
        assert host.started and host.tags_loaded == 2
        assert [str(refusal) for refusal in host.tags_refused] == [
            "tag 'WH/WHK01/Cooker01/Stray' in cooker01.tags.json is refused: "
            "it declares no machine (equipment_id)"
        ]
        assert host.control_runtime is not None and host.control_runtime.started

        status = client.get("/api/v1/ot/control/status")
        assert status.status_code == 200, status.text
        body = status.json()
        assert body["started"] is True and body["mqtt"]["mode"] == "none"
        assert body["changeover"]["areas"]["cooker"]["cip_policy"] == "skip"
        assert body["engine"]["tag_configs"] == 1

        adapters = client.get("/v1/adapters").json()
        assert "forge-ot" in {a["adapter_id"] for a in adapters}
        # admitted at its mount on the agreement it presents (FB-164)
        release = tree_release()
        listed = next(a for a in adapters if a["adapter_id"] == "forge-ot")
        assert (listed["instance_id"], listed["release"]) == ("forge-ot-test-1", release.name)
        health = client.get("/v1/adapters/forge-ot/health").json()
        assert health["agreement"] == {
            "release": release.name,
            "release_hash": release.hash,
            "kind": "ot",
            "instance_id": "forge-ot-test-1",
        }
        info = client.get("/v1/info").json()
        assert info["ot_module"]["started"] is True and info["ot_module"]["tags_loaded"] == 2
        assert info["ot_module"]["tags_refused"] == {
            "count": 1,
            "first": [
                {
                    "file": "cooker01.tags.json",
                    "path": "WH/WHK01/Cooker01/Stray",
                    "cause": "it declares no machine (equipment_id)",
                }
            ],
        }
        assert info["ot_module"]["adapter_state"] == "DEGRADED"
        # with the hub's link server off the hosted module sends nothing, and says so (FB-373)
        assert info["ot_module"]["hub_link"] == {
            "state": "not linked",
            "cause": "the hub gave no link address: its link server is not running",
        }

        assert client.get("/api/v1/ot/changeover/cooker").json()["mes_state"] is None
        assert client.get("/api/v1/ot/namespaces").status_code == 200  # i3X browse mounted too
        assert client.get("/api/v1/ot/control/tags").json()[0]["tag_path"] == SP

    assert not host.started and host.adapter.state.value == "STOPPED"


def test_hub_without_config_has_no_ot_routes(no_grpc) -> None:
    app = hub_app()
    assert app.state.ot_module is None
    with TestClient(app) as client:
        assert client.get("/api/v1/ot/control/status").status_code == 404
        assert client.get("/v1/info").json()["ot_module"] is None


def test_invalid_config_fails_startup(tmp_path, monkeypatch, no_grpc) -> None:
    path = tmp_path / "broken.json"
    path.write_text('{"changeover_areas": [{"area": "cooker"}]}', encoding="utf-8")
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(path))
    app = hub_app()
    with pytest.raises(ConfigError), TestClient(app):
        pass


def test_hosted_module_with_unreachable_plc_is_fault_isolated(
    tmp_path, monkeypatch, no_grpc
) -> None:
    """A PLC that refuses connections leaves its provider FAILED; the hub still serves (FB-069)."""
    config = json.loads(write_config(tmp_path).read_text(encoding="utf-8"))
    config["connections"] = [
        {"name": "WHK01", "endpoint": "opc.tcp://127.0.0.1:1", "request_timeout_ms": 500}
    ]
    config["connection_poll_seconds"] = 0
    path = tmp_path / "ot-control-plc.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(path))
    monkeypatch.setenv("FORGE_OT_TAGS_DIR", str(write_tags(tmp_path)))
    app = hub_app()
    host = app.state.ot_module

    with TestClient(app) as client:
        assert host.started
        runtime = host.control_runtime
        assert runtime is not None and runtime.connections is not None
        assert runtime.connections.engine is host.acquisition

        body = client.get("/api/v1/ot/control/connections").json()
        assert body["total"] == 1 and body["connected"] == 0
        conn = body["connections"]["WHK01"]
        assert conn["provider_state"] == "failed" and conn["last_error"]
        assert conn["next_retry_at"] is not None

        retry = client.post("/api/v1/ot/control/connections/WHK01/restart")
        assert retry.status_code == 200 and retry.json()["failures"] == 2
        assert client.get("/api/v1/ot/namespaces").status_code == 200
        # The Standard tag has a provider now, but no live link: the engine reports the failure.
        assert client.get("/api/v1/ot/control/status").json()["connections"]["total"] == 1

    assert not host.started


@pytest.mark.parametrize("instance", [None, "", "Forge_OT", "forge-ot\n", "x" * 64], ids=ascii)
def test_the_mount_is_refused_without_a_valid_instance_id_and_the_hub_starts(
    instance, tmp_path, monkeypatch, no_grpc
) -> None:
    """A missing or invalid FORGE_OT_INSTANCE_ID refuses the hosted module at its mount
    (agreement-incomplete, FB-164); the hub starts without it and says why."""
    if instance is None:
        monkeypatch.delenv("FORGE_OT_INSTANCE_ID", raising=False)
    else:
        monkeypatch.setenv("FORGE_OT_INSTANCE_ID", instance)
    monkeypatch.setenv("FORGE_OT_CONTROL_CONFIG", str(write_config(tmp_path)))
    app = hub_app()
    assert app.state.ot_module is None
    with TestClient(app) as client:
        shown = client.get("/v1/info").json()["ot_module"]
        assert shown["admitted"] is False and shown["cause"] == "agreement-incomplete"
        assert "instance_id" in shown["refusal"]
        assert client.get("/api/v1/ot/control/status").status_code == 404
        health = client.get("/v1/adapters/forge-ot/health").json()
        assert health["last_refusal"].startswith("agreement-incomplete:")
