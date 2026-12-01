#!/usr/bin/env python3
"""Seed the remote/compose MLflow tracking server with the champion model if missing."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import joblib
import mlflow
import pandas as pd
from mlflow.models import infer_signature
from mlflow.tracking import MlflowClient

os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("seed_registry")

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MODELS_DIR = REPO_ROOT / "models"


def seed_champion_model() -> None:
    """Ensure predictive-autoscaler@champion exists in the target MLflow Registry."""
    tracking_uri = os.getenv("MLFLOW_TRACKING_URI", "http://mlflow-server:5000")
    model_name = os.getenv("MODEL_NAME", "predictive-autoscaler")
    model_alias = os.getenv("MODEL_ALIAS", "champion")

    mlflow.set_tracking_uri(tracking_uri)
    client = MlflowClient(tracking_uri)

    try:
        existing = client.get_model_version_by_alias(model_name, model_alias)
        log.info(
            "Model '%s@%s' (v%s) already registered at %s; skipping seed.",
            model_name,
            model_alias,
            existing.version,
            tracking_uri,
        )
        return
    except Exception:
        log.info("Champion alias not found at %s; seeding '%s'...", tracking_uri, model_name)

    meta_path = MODELS_DIR / "champion_model_metadata.json"
    joblib_path = MODELS_DIR / "champion_model.joblib"
    if not joblib_path.exists():
        log.warning("No local champion_model.joblib at %s; skipping registry seed.", joblib_path)
        return

    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    features = meta.get("features") or [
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
    sample_x = pd.DataFrame([{col: 1.0 for col in features}], dtype="float64")
    model = joblib.load(joblib_path)
    sample_y = model.predict(sample_x)
    signature = infer_signature(sample_x, sample_y)

    mlflow.set_experiment(os.getenv("MLFLOW_EXPERIMENT_NAME", "predictive-autoscaling-workload"))
    with mlflow.start_run(run_name=meta.get("champion_run_name", "lightgbm-tuned")) as run:
        mlflow.log_param("model_type", meta.get("champion_model_type", "lightgbm_tuned"))
        mlflow.log_param("horizon_seconds", meta.get("horizon_seconds", 60))
        for k, v in (meta.get("parameters") or {}).items():
            mlflow.log_param(k, v)
        for k, v in (meta.get("metrics") or {}).items():
            if isinstance(v, (int, float)):
                mlflow.log_metric(k, float(v))

        module_name = type(model).__module__
        if "lightgbm" in module_name:
            model_info = mlflow.lightgbm.log_model(
                model, name="model", signature=signature, input_example=sample_x
            )
        else:
            model_info = mlflow.sklearn.log_model(
                model, name="model", signature=signature, input_example=sample_x
            )
        source_uri = model_info.model_uri
        run_id = run.info.run_id

    try:
        client.get_registered_model(model_name)
    except Exception:
        client.create_registered_model(
            name=model_name,
            description="Predictive autoscaling workload forecaster (horizon 60s).",
        )

    mv = client.create_model_version(
        name=model_name,
        source=source_uri,
        run_id=run_id,
        description="Seeded champion model for Docker Compose orchestration (LK-09)",
    )
    client.transition_model_version_stage(
        name=model_name,
        version=mv.version,
        stage="Production",
        archive_existing_versions=True,
    )
    client.set_registered_model_alias(name=model_name, alias=model_alias, version=mv.version)
    log.info("Seeded '%s@%s' as v%s at %s.", model_name, model_alias, mv.version, tracking_uri)


if __name__ == "__main__":
    seed_champion_model()
