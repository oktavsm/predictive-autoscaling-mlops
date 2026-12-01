#!/usr/bin/env python3
"""
Prometheus-Instrumented MLflow Model Serving Server (LK-11)
===========================================================
Serves the Production @champion model from MLflow Model Registry via standard
MLflow REST endpoints (/ping, /invocations) while exposing operational,
resource, and prediction-drift metrics on /metrics for Prometheus scraping.
"""

from __future__ import annotations

import logging
import os
import resource
import socket
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List

import joblib
import mlflow
import mlflow.pyfunc
import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("mlflow-model-server")

MODEL_NAME = os.getenv("MODEL_NAME", "predictive-autoscaler")
MODEL_ALIAS = os.getenv("MODEL_ALIAS", "champion")
TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://mlflow-server:5000")
DRIFT_REFERENCE_PATH = os.getenv(
    "DRIFT_REFERENCE_PATH", "/app/data/processed/metrics_demo_processed.csv"
)
DRIFT_PSI_THRESHOLD = float(os.getenv("DRIFT_PSI_THRESHOLD", "0.20"))
REPLICA_ID = os.getenv("REPLICA_ID") or socket.gethostname()

FEATURE_COLUMNS: List[str] = [
    "request_rate",
    "php_cpu_cores",
    "p95_latency_seconds",
    "php_memory_mb",
    "rps_lag1",
    "rps_lag2",
    "cpu_lag1",
    "cpu_lag2",
    "rps_roll_mean_30s",
    "rps_roll_mean_60s",
    "rps_roll_std_60s",
    "rps_delta",
    "cpu_delta",
    "hour",
    "minute",
]

# ---------------------------------------------------------------------------
# Prometheus Metrics (Operational, Model Performance, Drift, & Resource)
# ---------------------------------------------------------------------------
MLFLOW_REQUESTS_TOTAL = Counter(
    "mlflow_model_requests_total",
    "Total HTTP requests served by the MLflow model serving replica",
    ["replica", "endpoint", "status"],
)
MLFLOW_INFERENCE_LATENCY = Histogram(
    "mlflow_model_inference_latency_seconds",
    "Model inference execution duration in seconds per replica",
    ["replica"],
    buckets=[0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0],
)
MLFLOW_PREDICTION_RPS = Gauge(
    "mlflow_model_prediction_rps",
    "Latest predicted t+60s workload RPS emitted by this replica",
    ["replica"],
)
MLFLOW_PREDICTION_HISTOGRAM = Histogram(
    "mlflow_model_prediction_score_rps",
    "Distribution of predicted t+60s workload RPS scores for drift monitoring",
    ["replica"],
    buckets=[5.0, 10.0, 20.0, 35.0, 50.0, 75.0, 100.0, 150.0],
)
MLFLOW_INPUT_RPS = Gauge(
    "mlflow_model_input_request_rate",
    "Latest observed input request_rate feature received by this replica",
    ["replica"],
)
MLFLOW_DRIFT_PSI = Gauge(
    "mlflow_model_prediction_drift_psi",
    "Rolling Population Stability Index (PSI) of live input request_rate vs training baseline",
    ["replica"],
)
MLFLOW_DRIFT_DETECTED = Gauge(
    "mlflow_model_drift_detected",
    "Binary drift alert status per replica (0 = STABLE, 1 = DRIFT_DETECTED)",
    ["replica"],
)
MLFLOW_PROCESS_CPU_SECONDS = Gauge(
    "mlflow_model_process_cpu_seconds_total",
    "Cumulative user+system CPU time consumed by the model serving process",
    ["replica"],
)
MLFLOW_PROCESS_MEMORY_MB = Gauge(
    "mlflow_model_process_memory_mb",
    "Resident Set Size (RSS) memory footprint in MB of the model serving process",
    ["replica"],
)
MLFLOW_MODEL_READY = Gauge(
    "mlflow_model_ready",
    "Model readiness state (1 = loaded and serving, 0 = unavailable)",
    ["replica"],
)

state: Dict[str, Any] = {
    "model": None,
    "model_uri": f"models:/{MODEL_NAME}@{MODEL_ALIAS}",
    "model_version": "unknown",
    "baseline_rps": np.array([], dtype=float),
    "recent_input_rps": deque(maxlen=32),
    "recent_pred_rps": deque(maxlen=32),
}


def _read_process_memory_mb() -> float:
    """Return live RSS memory in MB from /proc/self/status with getrusage fallback."""
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                kb = float(line.split()[1])
                return round(kb / 1024.0, 2)
    except OSError:
        pass
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(float(rss_kb) / 1024.0, 2)


def _refresh_process_metrics() -> None:
    """Update CPU seconds and resident memory gauges for this replica."""
    usage = resource.getrusage(resource.RUSAGE_SELF)
    MLFLOW_PROCESS_CPU_SECONDS.labels(replica=REPLICA_ID).set(
        round(float(usage.ru_utime + usage.ru_stime), 6)
    )
    MLFLOW_PROCESS_MEMORY_MB.labels(replica=REPLICA_ID).set(_read_process_memory_mb())


def compute_rolling_psi(
    expected: np.ndarray, actual: np.ndarray, num_bins: int = 6, epsilon: float = 0.02
) -> float:
    """Calculate smoothed equal-width PSI bounded by [P2, P98] of reference baseline."""
    expected = expected[np.isfinite(expected)]
    actual = actual[np.isfinite(actual)]
    if len(expected) < 3 or len(actual) < 3:
        return 0.0
    lo, hi = np.percentile(expected, [2, 98])
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        lo, hi = float(np.min(expected)) - 1e-5, float(np.max(expected)) + 1e-5
    if hi <= lo:
        hi = lo + 1e-5
    edges = np.linspace(lo, hi, max(2, num_bins) + 1)
    edges[0], edges[-1] = -np.inf, np.inf
    exp_counts, _ = np.histogram(expected, bins=edges)
    act_counts, _ = np.histogram(actual, bins=edges)
    exp_pct = exp_counts / len(expected) + epsilon
    act_pct = act_counts / len(actual) + epsilon
    exp_pct /= exp_pct.sum()
    act_pct /= act_pct.sum()
    return float(max(0.0, np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct))))


def _load_baseline_reference() -> np.ndarray:
    """Load baseline request_rate distribution from processed reference CSV."""
    candidates = [
        Path(DRIFT_REFERENCE_PATH),
        Path("data/processed/metrics_demo_processed.csv"),
        Path("/app/data/processed/metrics_demo_processed.csv"),
    ]
    for path in candidates:
        if path.exists():
            try:
                series = pd.to_numeric(pd.read_csv(path)["request_rate"], errors="coerce").dropna()
                if len(series) >= 3:
                    logger.info(
                        "Loaded drift baseline (%d samples, mean=%.2f RPS) from %s",
                        len(series),
                        float(series.mean()),
                        path,
                    )
                    return series.to_numpy(dtype=float)
            except Exception as exc:
                logger.warning("Failed reading baseline CSV %s: %s", path, exc)
    return np.array([], dtype=float)


def load_champion_model() -> bool:
    """Load @champion from MLflow Model Registry, falling back to local artifact."""
    mlflow.set_tracking_uri(TRACKING_URI)
    for attempt in range(1, 6):
        try:
            from mlflow.tracking import MlflowClient

            client = MlflowClient(TRACKING_URI)
            mv = client.get_model_version_by_alias(MODEL_NAME, MODEL_ALIAS)
            uri = f"models:/{MODEL_NAME}/{mv.version}"
            loaded = mlflow.pyfunc.load_model(uri)
            state["model"] = loaded
            state["model_uri"] = uri
            state["model_version"] = f"v{mv.version}"
            MLFLOW_MODEL_READY.labels(replica=REPLICA_ID).set(1.0)
            logger.info("Replica %s loaded %s from %s", REPLICA_ID, uri, TRACKING_URI)
            return True
        except Exception as exc:
            logger.warning(
                "Attempt %d/5 loading registry model %s@%s failed: %s",
                attempt,
                MODEL_NAME,
                MODEL_ALIAS,
                exc,
            )
            if attempt < 5:
                time.sleep(2)

    for candidate in (
        Path("models/champion_model.joblib"),
        Path("/app/models/champion_model.joblib"),
    ):
        if candidate.exists():
            try:
                state["model"] = joblib.load(candidate)
                state["model_uri"] = f"file://{candidate}"
                state["model_version"] = "local-joblib"
                MLFLOW_MODEL_READY.labels(replica=REPLICA_ID).set(1.0)
                logger.info("Replica %s loaded local fallback model %s", REPLICA_ID, candidate)
                return True
            except Exception as exc:
                logger.warning("Failed loading local fallback model %s: %s", candidate, exc)

    MLFLOW_MODEL_READY.labels(replica=REPLICA_ID).set(0.0)
    return False


def _parse_invocations_payload(payload: Dict[str, Any]) -> pd.DataFrame:
    """Parse MLflow-standard scoring payload into a typed 15-feature DataFrame."""
    if "dataframe_records" in payload:
        df = pd.DataFrame(payload["dataframe_records"])
    elif "dataframe_split" in payload:
        split = payload["dataframe_split"]
        df = pd.DataFrame(split["data"], columns=split["columns"])
    elif "instances" in payload:
        df = pd.DataFrame(payload["instances"])
    elif "inputs" in payload:
        inputs = payload["inputs"]
        df = pd.DataFrame(inputs if isinstance(inputs, list) else [inputs])
    elif isinstance(payload, dict) and "request_rate" in payload:
        df = pd.DataFrame([payload])
    else:
        raise HTTPException(
            status_code=422,
            detail="Unsupported payload. Provide dataframe_records, dataframe_split, or instances.",
        )

    if df.empty:
        raise HTTPException(status_code=422, detail="Input payload contains zero rows.")

    req = pd.to_numeric(df.get("request_rate", 10.0), errors="coerce").fillna(10.0)
    cpu = pd.to_numeric(df.get("php_cpu_cores", 0.25), errors="coerce").fillna(0.25)
    defaults = {
        "request_rate": req,
        "php_cpu_cores": cpu,
        "p95_latency_seconds": 0.035,
        "php_memory_mb": 110.0,
        "rps_lag1": req,
        "rps_lag2": req,
        "cpu_lag1": cpu,
        "cpu_lag2": cpu,
        "rps_roll_mean_30s": req,
        "rps_roll_mean_60s": req,
        "rps_roll_std_60s": 0.0,
        "rps_delta": 0.0,
        "cpu_delta": 0.0,
        "hour": 12.0,
        "minute": 0.0,
    }
    for col in FEATURE_COLUMNS:
        if col not in df.columns:
            df[col] = defaults[col]
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(
            defaults[col] if not isinstance(defaults[col], pd.Series) else 0.0
        )

    return df[FEATURE_COLUMNS].astype("float64")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    state["baseline_rps"] = _load_baseline_reference()
    load_champion_model()
    MLFLOW_DRIFT_PSI.labels(replica=REPLICA_ID).set(0.0)
    MLFLOW_DRIFT_DETECTED.labels(replica=REPLICA_ID).set(0.0)
    _refresh_process_metrics()
    yield


app = FastAPI(
    title="MLflow Model Serving with Prometheus Telemetry",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/ping")
@app.get("/health")
def ping() -> Dict[str, Any]:
    _refresh_process_metrics()
    return {
        "status": "ok",
        "replica": REPLICA_ID,
        "model_loaded": state["model"] is not None,
        "model_uri": state["model_uri"],
        "model_version": state["model_version"],
    }


@app.post("/invocations")
async def invocations(request: Request, response: Response) -> Dict[str, Any]:
    model = state.get("model")
    if model is None:
        MLFLOW_REQUESTS_TOTAL.labels(
            replica=REPLICA_ID, endpoint="/invocations", status="503"
        ).inc()
        raise HTTPException(status_code=503, detail="Model not loaded")

    try:
        payload = await request.json()
    except Exception as exc:
        MLFLOW_REQUESTS_TOTAL.labels(
            replica=REPLICA_ID, endpoint="/invocations", status="400"
        ).inc()
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    df = _parse_invocations_payload(payload)
    if hasattr(model, "metadata") and model.metadata and model.metadata.get_input_schema():
        for col in model.metadata.get_input_schema().inputs:
            if col.name in df.columns:
                t_str = str(col.type).lower()
                if "int" in t_str or "long" in t_str:
                    df[col.name] = df[col.name].round().astype("int64")
                elif "float" in t_str or "double" in t_str:
                    df[col.name] = df[col.name].astype("float64")

    t0 = time.perf_counter()
    raw_preds = model.predict(df)
    elapsed_s = time.perf_counter() - t0

    preds = [max(0.0, round(float(v), 4)) for v in np.atleast_1d(raw_preds)]
    input_rps_vals = df["request_rate"].to_numpy(dtype=float)

    MLFLOW_INFERENCE_LATENCY.labels(replica=REPLICA_ID).observe(elapsed_s)
    MLFLOW_REQUESTS_TOTAL.labels(replica=REPLICA_ID, endpoint="/invocations", status="200").inc()
    MLFLOW_PREDICTION_RPS.labels(replica=REPLICA_ID).set(float(np.mean(preds)))
    MLFLOW_INPUT_RPS.labels(replica=REPLICA_ID).set(float(np.mean(input_rps_vals)))
    for p_val in preds:
        MLFLOW_PREDICTION_HISTOGRAM.labels(replica=REPLICA_ID).observe(p_val)
        state["recent_pred_rps"].append(p_val)
    for r_val in input_rps_vals:
        state["recent_input_rps"].append(float(r_val))

    if len(state["baseline_rps"]) >= 3 and len(state["recent_input_rps"]) >= 3:
        psi = round(
            compute_rolling_psi(
                state["baseline_rps"],
                np.array(state["recent_input_rps"], dtype=float),
            ),
            4,
        )
        MLFLOW_DRIFT_PSI.labels(replica=REPLICA_ID).set(psi)
        MLFLOW_DRIFT_DETECTED.labels(replica=REPLICA_ID).set(
            1.0 if psi >= DRIFT_PSI_THRESHOLD else 0.0
        )

    _refresh_process_metrics()
    response.headers["X-Replica-Id"] = REPLICA_ID
    return {"predictions": preds}


@app.get("/metrics")
def metrics() -> Response:
    _refresh_process_metrics()
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
