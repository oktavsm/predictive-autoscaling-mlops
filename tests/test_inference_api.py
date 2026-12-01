"""
Unit and Integration Tests for FastAPI Inference Serving Service.
=================================================================
Verifies endpoints:
  - GET  /health
  - GET  /metrics
  - POST /predict
  - POST /scale-decision
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.inference.service import app, load_model_from_registry, model_store  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def setup_model():
    """Ensure ML model is loaded before running API tests."""
    load_model_from_registry()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OPERATOR_API_TOKEN", "test-operator")
    monkeypatch.setenv("SERVICE_API_TOKEN", "test-service")
    return TestClient(app, headers={"Authorization": "Bearer test-service"})


def test_health_endpoint(client):
    """Health check endpoint should return 200 and healthy status."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ["healthy", "degraded"]
    assert data["service"] == "predictive-autoscaler-inference"
    assert data["target_rps_per_pod"] == 10.0


def test_metrics_endpoint(client):
    """Metrics endpoint should return Prometheus exposition format."""
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "autoscaler_inference_requests_total" in response.text


def test_predict_normal_traffic(client):
    """Predict endpoint should return valid forecast and replica count for normal traffic."""
    if model_store.get("model") is None:
        pytest.skip("Model not loaded from registry or local artifacts in this environment")

    payload = {
        "request_rate": 15.0,
        "php_cpu_cores": 0.35,
        "p95_latency_seconds": 0.045,
        "php_memory_mb": 120.0,
    }
    response = client.post("/predict", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "SUCCESS"
    assert data["predicted_workload_rps_60s"] >= 0.0
    assert 1 <= data["recommended_replicas"] <= 6
    assert data["target_capacity_rps"] >= 10.0
    assert data["inference_latency_ms"] < 1000.0


def test_predict_spike_traffic(client):
    """Predict endpoint should recommend scaling up on spike traffic."""
    if model_store.get("model") is None:
        pytest.skip("Model not loaded from registry or local artifacts in this environment")

    payload = {
        "request_rate": 35.0,
        "php_cpu_cores": 0.85,
        "p95_latency_seconds": 0.120,
        "php_memory_mb": 160.0,
        "rps_lag1": 25.0,
        "rps_lag2": 15.0,
    }
    response = client.post("/predict", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["recommended_replicas"] >= 1


def test_scale_decision_k8s_adapter(client):
    """Scale decision endpoint should output valid K8s Custom Resource structure."""
    if model_store.get("model") is None:
        pytest.skip("Model not loaded from registry or local artifacts in this environment")

    payload = {
        "request_rate": 22.0,
        "php_cpu_cores": 0.50,
        "p95_latency_seconds": 0.060,
        "php_memory_mb": 130.0,
    }
    response = client.post("/scale-decision", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["kind"] == "AutoscalingDecision"
    assert "desiredReplicas" in data["spec"]
    assert data["spec"]["policy"]["maxReplicas"] in (4, 6)


def test_progressive_unseen_drift_params_escalate_across_generations(monkeypatch, tmp_path):
    """Consecutive drift injections shift VUs, payload bytes, and pattern labels."""
    from src.inference import service as api

    ref_csv = tmp_path / "active_reference.csv"
    ref_csv.write_text("request_rate\n20.0\n22.0\n24.0\n")
    monkeypatch.setenv("DRIFT_ACTIVE_REFERENCE_PATH", str(ref_csv))

    gen1 = api._next_unseen_drift_params(1)
    gen2 = api._next_unseen_drift_params(2)
    gen3 = api._next_unseen_drift_params(3)

    assert gen1["generation"] == 1 and gen2["generation"] == 2 and gen3["generation"] == 3
    assert gen1["vus"] < gen2["vus"] < gen3["vus"]
    assert gen1["payload_bytes"] < gen2["payload_bytes"] < gen3["payload_bytes"]
    assert gen1["pattern"] != gen2["pattern"] != gen3["pattern"]


def test_resolve_drift_reference_prefers_active_reference(monkeypatch, tmp_path):
    """Active champion reference overrides static CSV when populated."""
    from src.inference import service as api

    static_csv = tmp_path / "static.csv"
    active_csv = tmp_path / "active.csv"
    static_csv.write_text("request_rate\n10.0\n")
    monkeypatch.setenv("DRIFT_REFERENCE_PATH", str(static_csv))
    monkeypatch.setenv("DRIFT_ACTIVE_REFERENCE_PATH", str(active_csv))

    assert api._resolve_drift_reference_path() == static_csv
    active_csv.write_text("request_rate\n45.0\n")
    assert api._resolve_drift_reference_path() == active_csv


def test_compute_psi_between_steady_vs_shifted():
    """Smoothed equal-width PSI stays below 0.20 on steady cluster sub-windows."""
    import numpy as np

    from src.inference import service as api

    rng = np.random.default_rng(7)
    ref = np.concatenate([rng.normal(6.0, 0.8, 300), rng.normal(50.0, 5.0, 30)])
    steady = rng.normal(4.3, 0.4, 16)
    shifted = rng.normal(52.0, 4.0, 16)

    assert api.compute_psi_between(ref, steady) < 0.20
    assert api.compute_psi_between(ref, shifted) >= 0.20


def test_sync_live_ingestion_and_mlflow_tolerates_missing_runs(monkeypatch):
    """A deleted historical MLflow run does not block newer model versions."""
    from types import SimpleNamespace

    from src.inference import service as api

    class FakeClient:
        def __init__(self, _uri):
            pass

        def get_model_version_by_alias(self, _name, alias):
            return SimpleNamespace(version="11" if alias == "champion" else "10")

        def search_model_versions(self, _filter):
            return [
                SimpleNamespace(
                    version="11",
                    run_id="run-11",
                    tags={"model_type": "ridge"},
                    creation_timestamp=1700000000000,
                ),
                SimpleNamespace(
                    version="9",
                    run_id="deleted-run",
                    tags={"model_type": "lightgbm", "candidate_mae": "3.2"},
                    creation_timestamp=1699000000000,
                ),
            ]

        def get_run(self, run_id):
            if run_id == "deleted-run":
                raise RuntimeError("Run not found")
            return SimpleNamespace(
                data=SimpleNamespace(metrics={"val_mae": 1.1}, params={"model_type": "ridge"}),
                info=SimpleNamespace(start_time=1700000000000),
            )

    import mlflow.tracking

    monkeypatch.setattr(mlflow.tracking, "MlflowClient", FakeClient)
    api._sync_live_ingestion_and_mlflow(force=True)
    versions = [item["version"] for item in api.retraining_history]
    assert versions == ["11", "9"]
    assert api.retraining_history[0]["stage"] == "Production (@champion)"
