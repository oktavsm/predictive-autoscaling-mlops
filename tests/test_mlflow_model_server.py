"""Unit tests for Prometheus-instrumented MLflow Model Serving Server (LK-11)."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.inference import mlflow_model_server as srv


class _DummyModel:
    def predict(self, df):
        return (df["request_rate"].to_numpy(dtype=float) * 1.25).tolist()


@pytest.fixture
def client(monkeypatch):
    srv.state["model"] = _DummyModel()
    srv.state["model_uri"] = "models:/predictive-autoscaler/1"
    srv.state["model_version"] = "v1"
    srv.state["baseline_rps"] = np.linspace(10.0, 35.0, 120)
    srv.state["recent_input_rps"].clear()
    srv.state["recent_pred_rps"].clear()
    monkeypatch.setattr(srv, "load_champion_model", lambda: True)
    monkeypatch.setattr(srv, "_load_baseline_reference", lambda: srv.state["baseline_rps"])
    with TestClient(srv.app) as c:
        yield c


def test_ping_and_metrics_endpoints(client):
    ping_resp = client.get("/ping")
    assert ping_resp.status_code == 200
    body = ping_resp.json()
    assert body["status"] == "ok"
    assert body["model_loaded"] is True

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert "mlflow_model_process_cpu_seconds_total" in metrics_resp.text
    assert "mlflow_model_process_memory_mb" in metrics_resp.text


def test_invocations_and_drift_metrics_transition(client):
    normal_payload = {
        "dataframe_records": [
            {
                "request_rate": rps,
                "php_cpu_cores": 0.30,
                "p95_latency_seconds": 0.05,
                "php_memory_mb": 90.0,
            }
            for rps in (14.0, 18.0, 22.0, 26.0, 30.0)
        ]
    }
    resp = client.post("/invocations", json=normal_payload)
    assert resp.status_code == 200
    assert "X-Replica-Id" in resp.headers
    assert len(resp.json()["predictions"]) == 5

    # Now push strongly shifted traffic to confirm rolling PSI detects drift
    srv.state["recent_input_rps"].clear()
    drift_payload = {
        "dataframe_split": {
            "columns": ["request_rate", "php_cpu_cores", "p95_latency_seconds", "php_memory_mb"],
            "data": [[95.0, 1.4, 0.40, 220.0] for _ in range(10)],
        }
    }
    drift_resp = client.post("/invocations", json=drift_payload)
    assert drift_resp.status_code == 200

    metrics_text = client.get("/metrics").text
    assert "mlflow_model_requests_total" in metrics_text
    assert "mlflow_model_inference_latency_seconds_bucket" in metrics_text
    assert "mlflow_model_prediction_rps" in metrics_text
    assert f'mlflow_model_drift_detected{{replica="{srv.REPLICA_ID}"}} 1.0' in metrics_text
