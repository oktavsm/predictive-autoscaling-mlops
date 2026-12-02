# GitHub Codespaces Setup Guide

This repository ships a ready-to-run GitHub Codespaces environment (`.devcontainer/`) with Python 3.12, Docker Compose (`docker-outside-of-docker`), `kubectl`, `k6`, `jq`, and automated environment bootstrap so reviewers and lecturers can run the entire MLOps stack in a browser without local setup.

## 1. Launch a Codespace

1. Open [https://github.com/oktavsm/predictive-autoscaling-mlops](https://github.com/oktavsm/predictive-autoscaling-mlops) or use the direct quickstart link:
   `https://codespaces.new/oktavsm/predictive-autoscaling-mlops?quickstart=1`
2. Select branch `main` and a 4-core / 8 GB RAM machine (configured via `hostRequirements` in `.devcontainer/devcontainer.json`).
3. Wait for container build and `.devcontainer/post-create.sh` to finish (~2 to 4 minutes on first boot). The bootstrap script automatically:
   - Installs all Python dependencies from `requirements-dev.txt`.
   - Creates `.env` from `.env.example` if not present.
   - Generates `data/processed/metrics_demo_processed.csv` from the committed `src/data/demo_metrics.csv` so all Docker Compose bind mounts and drift baselines work immediately without external S3 credentials.

## 2. Verify Code Quality & Tests

Run these commands in the Codespace terminal to verify the environment:

```bash
python --version
ruff check .
ruff format --check .
pytest -q tests/test_dataset.py tests/test_model_registry.py tests/test_inference_api.py tests/test_mlflow_model_server.py
```

## 3. Run the Full 7-Service Docker Compose Stack

Launch MinIO, MLflow Tracking & Model Registry, FastAPI Inference API, 3 horizontally replicated MLflow serving containers, Streamlit Operations Console, Prometheus, and Grafana:

```bash
docker compose up -d --build --wait
docker compose ps
```

All 9 containers converge to `Up (healthy)` and auto-forward through the VS Code **Ports** tab:

| Port | Service | Path / Default Login |
| :--- | :--- | :--- |
| `3000` | Grafana Observability Dashboard | `/d/lk11-mlflow-observability` (`admin` / `admin123` from `.env`) |
| `9090` | Prometheus UI & Targets | `/targets` (5/5 `UP`, including 3/3 `mlflow-model-serve` via DNS SD) |
| `8501` | Streamlit Operations Console | `/` |
| `8000` | FastAPI Inference API | `/docs` and `/health` |
| `5000` | MLflow Tracking & Model Registry | `/` (`predictive-autoscaler@champion`) |
| `8081` | MLflow Model Serve Replica | `/ping`, `/invocations`, `/metrics` |
| `9001` | MinIO S3 Console | `/` (`minioadmin` / `minioadmin123` from `.env`) |

Forwarded ports default to `private` so only the authenticated Codespace user can access them.

## 4. Run the 3-Replica Workload & Drift Simulation

With the Compose stack running, execute the two-phase simulation (normal traffic followed by a data-drift surge across all 3 serving replicas):

```bash
python3 scripts/simulate_lk11_workload.py --normal-seconds 45 --drift-seconds 45 --concurrency 6
```

Open the forwarded **Grafana** (`3000`) and **Prometheus** (`9090`) URLs from the **Ports** tab to observe balanced per-replica throughput, P50/P95 latency against the 100 ms SLO, prediction score divergence, PSI crossing the `0.20` drift threshold, and per-replica CPU and memory usage.

When finished, stop the stack while keeping volumes intact:

```bash
docker compose down
```

## 5. Optional: Notebooks & Cluster Access

- **Exploratory Data Analysis:** Open `notebooks/01_initial_eda.ipynb`, pick the `Python 3.12` interpreter, and run all cells against the committed `src/data/demo_metrics.csv`.
- **Kubernetes Manifests:** If connecting to an external K3s cluster, inject your kubeconfig via a GitHub Codespaces secret (`KUBECONFIG_BASE64`) rather than committing credentials:
  ```bash
  mkdir -p ~/.kube
  echo "$KUBECONFIG_BASE64" | base64 -d > ~/.kube/config
  chmod 600 ~/.kube/config
  kubectl get nodes
  ```
