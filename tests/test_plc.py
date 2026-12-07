"""PLC repair regressions: evidence, guarded writes, readback, rollback and stale plans."""

import importlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

wb = importlib.import_module("src.workbench.app")
plc = importlib.import_module("src.workbench.plc")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    with TestClient(wb.app) as c:
        yield c


def state(client):
    response = client.get("/api/plc/state")
    assert response.status_code == 200
    return response.json()


def inject(client, scenario):
    response = client.post(
        "/api/plc/scenario",
        json={"scenario": scenario, "expected_revision": state(client)["plant"]["revision"]},
    )
    assert response.status_code == 200
    return response.json()["plant"]


def diagnose(client):
    response = client.post(
        "/api/plc/diagnose", json={"expected_revision": state(client)["plant"]["revision"]}
    )
    assert response.status_code == 200
    return response.json()


def execute(client, report, approved=True):
    return client.post(
        f"/api/plc/runs/{report['id']}/execute",
        json={"approved": approved, "expected_revision": report["revision"]},
    )


@pytest.mark.parametrize(
    ("scenario", "code", "repairable"),
    [
        ("mapping", "READY_MAPPING", True),
        ("watchdog", "WATCHDOG_CONFIG", True),
        ("io_offline", "IO_OFFLINE", False),
        ("heartbeat", "HEARTBEAT_FROZEN", False),
        ("handshake", "HANDSHAKE_TIMEOUT", False),
        ("safety", "SAFETY_OPEN", False),
        ("quality", "DATA_QUALITY", False),
        ("normal", None, False),
    ],
)
def test_diagnosis_follows_evidence(client, scenario, code, repairable):
    inject(client, scenario)
    report = diagnose(client)
    assert report["synthetic"] is True
    assert report["observation"]["time_basis"] == "virtual-ms"
    assert len(report["observation"]["samples"]) == 3
    assert [f["code"] for f in report["findings"]] == ([code] if code else [])
    assert bool(report["plan"]) is repairable
    assert state(client)["runs"][0]["id"] == report["id"]
    if not repairable:
        assert execute(client, report).status_code == 409


@pytest.mark.parametrize("scenario", ["mapping", "watchdog"])
def test_repair_modifies_config_readback_and_restores_backup(client, scenario):
    original = inject(client, scenario)
    report = diagnose(client)
    response = execute(client, report)
    assert response.status_code == 200
    action = response.json()
    assert action["status"] == "verified"
    assert action["validation"]["findings"] == []
    assert action["validation"]["observation"]["robot_ack"] is True
    current = state(client)
    assert current["plant"]["config"] == plc.BASELINE
    assert current["plant"]["revision"] == original["revision"] + 1
    assert current["actions"][0] == action
    assert execute(client, report).json()["id"] == action["id"]
    assert state(client)["plant"]["revision"] == current["plant"]["revision"]
    rollback = client.post(
        f"/api/plc/actions/{action['id']}/rollback",
        json={"approved": True, "expected_revision": action["applied_revision"]},
    )
    assert rollback.status_code == 200
    restored = state(client)
    assert restored["plant"]["config"] == original["config"]
    assert restored["plant"]["revision"] == original["revision"] + 2
    assert restored["observation"]["robot_ack"] is False
    assert execute(client, report).json()["rolled_back"] is True
    assert state(client)["plant"]["config"] == original["config"]


def test_requires_confirmation_and_rejects_client_patches(client):
    report = diagnose(client)
    assert execute(client, report, False).status_code == 422
    assert execute(client, report, "true").status_code == 422
    response = client.post(
        f"/api/plc/runs/{report['id']}/execute",
        json={
            "approved": True,
            "expected_revision": report["revision"],
            "patch": {"safety_closed": True},
        },
    )
    assert response.status_code == 422
    assert state(client)["actions"] == []


def test_stale_plan_and_backup_never_overwrite_new_state(client):
    report = diagnose(client)
    inject(client, "normal")
    assert execute(client, report).status_code == 409
    inject(client, "mapping")
    action = execute(client, diagnose(client)).json()
    new = inject(client, "safety")
    response = client.post(
        f"/api/plc/actions/{action['id']}/rollback",
        json={"approved": True, "expected_revision": new["revision"]},
    )
    assert response.status_code == 409
    assert state(client)["plant"] == new


def mutate(client, key, value):
    state(client)
    db = wb.connection()
    with db:
        plant = json.loads(db.execute("SELECT payload FROM plc_twin WHERE id=1").fetchone()[0])
        plant[key] = value
        db.execute("UPDATE plc_twin SET payload=? WHERE id=1", (json.dumps(plant),))
    db.close()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cpu_mode", "RUN"),
        ("robot_moving", True),
        ("isolated", False),
        ("safety_closed", False),
        ("data_quality", "bad"),
    ],
)
def test_repair_preconditions_rechecked_at_execution(client, key, value):
    report = diagnose(client)
    mutate(client, key, value)
    assert execute(client, report).status_code == 409
    assert state(client)["actions"] == []
    assert state(client)["plant"][key] == value


def test_failed_validation_automatically_restores_config(client, monkeypatch):
    report = diagnose(client)
    original = state(client)["plant"]
    real_observe = plc.observe

    def failing_readback(plant):
        result = real_observe(plant)
        if plant["revision"] > original["revision"]:
            result["robot_ack"] = False
        return result

    monkeypatch.setattr(plc, "observe", failing_readback)
    action = execute(client, report).json()
    assert action["status"] == "auto_rolled_back"
    assert action["rolled_back"] is True
    assert state(client)["plant"]["config"] == original["config"]
    assert state(client)["plant"]["revision"] == original["revision"] + 2
    assert action["before"] == original


def test_plan_expiration(client):
    report = diagnose(client)
    report["created_at"] = "2000-01-01T00:00:00+00:00"
    db = wb.connection()
    with db:
        db.execute("UPDATE plc_runs SET payload=? WHERE id=?", (json.dumps(report), report["id"]))
    db.close()
    assert execute(client, report).status_code == 409
    assert state(client)["actions"] == []


def test_concurrent_double_execution_is_idempotent(client):
    report = diagnose(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: execute(client, report), range(2)))
    assert all(r.status_code == 200 for r in responses)
    assert responses[0].json()["id"] == responses[1].json()["id"]
    assert len(state(client)["actions"]) == 1


def test_bad_data_never_becomes_healthy(client):
    inject(client, "quality")
    report = diagnose(client)
    assert report["observation"]["configured_ready"] is None
    assert report["observation"]["safety_closed"] is None
    assert report["observation"]["robot_ack"] is None
    assert report["plan"] is None
    assert len(report["findings"]) == 1
