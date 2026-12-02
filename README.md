# Predictive Autoscaling MLOps

[![MLOps CI/CD](https://github.com/oktavsm/predictive-autoscaling-mlops/actions/workflows/mlops-ci.yaml/badge.svg?branch=main)](https://github.com/oktavsm/predictive-autoscaling-mlops/actions/workflows/mlops-ci.yaml)
[![MLOps Automation](https://github.com/oktavsm/predictive-autoscaling-mlops/actions/workflows/mlops-automation.yaml/badge.svg?branch=main)](https://github.com/oktavsm/predictive-autoscaling-mlops/actions/workflows/mlops-automation.yaml)
[![Open in GitHub Codespaces](https://img.shields.io/badge/GitHub-Codespaces-181717?logo=github&logoColor=white)](https://codespaces.new/oktavsm/predictive-autoscaling-mlops?quickstart=1)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![MLflow](https://img.shields.io/badge/MLflow-0194E2?logo=mlflow&logoColor=white)](https://mlflow.org/)
[![DVC](https://img.shields.io/badge/DVC-945DD6?logo=dvc&logoColor=white)](https://dvc.org/)
[![Kubernetes K3s](https://img.shields.io/badge/Kubernetes-K3s-326CE5?logo=kubernetes&logoColor=white)](https://k3s.io/)
[![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?logo=prometheus&logoColor=white)](https://prometheus.io/)
[![Grafana](https://img.shields.io/badge/Grafana-F46800?logo=grafana&logoColor=white)](https://grafana.com/)
[![Docker Compose](https://img.shields.io/badge/Docker%20Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yaml)

Time-series workload forecasting and proactive Horizontal Pod Autoscaling (HPA) platform for containerized PHP-FPM microservices on Kubernetes.

Standard Kubernetes HPA reacts only after observed CPU or request metrics cross a configured threshold. Because pulling images, starting runtimes, and initializing application containers takes 30 to 90 seconds (measured mean around 45 seconds on our cluster), sudden traffic bursts saturate active pods before new replicas reach `Ready`. This project forecasts incoming request rate 60 seconds ahead (4 steps at 15-second intervals), exposes the trained model through FastAPI and horizontally replicated MLflow serving containers, monitors serving latency and Population Stability Index (PSI) data drift in Prometheus and Grafana, and feeds proactive replica recommendations to Kubernetes.

## Architecture

```mermaid
flowchart LR
    subgraph Workload["Target Application & Traffic"]
        Client["Web Client / Users"] --> Proxy["Caddy Reverse Proxy"]
        k6["k6 Load Generator"] --> Proxy
        Proxy --> App["Kubernetes Service<br/>(Laravel PHP-FPM Pods)"]
    end

    subgraph Telemetry["Observability & Storage"]
        App --> Prom["Prometheus<br/>(5s / 15s Scrape)"]
        Proxy --> Prom
        Prom --> Graf["Grafana Dashboards"]
        MinIO["MinIO S3<br/>(DVC & Artifacts)"]
    end

    subgraph MLOps["Training, Registry & Serving"]
        Prom --> ETL["Ingestion & Preprocessing<br/>(DVC Versioned)"]
        ETL --> MinIO
        ETL --> MLflow["MLflow Tracking<br/>& Model Registry"]
        MinIO --> MLflow
        MLflow --> API["FastAPI Inference API<br/>(:8000 /predict, /metrics)"]
        MLflow --> Replicas["MLflow Model Serve (3x)<br/>(:8080 /invocations, /metrics)"]
        API --> Prom
        Replicas --> Prom
        API --> Dash["Streamlit Ops Console<br/>(:8501)"]
    end

    subgraph Control["Autoscaling Loop"]
        API --> Policy["Predictive Scaling Policy<br/>(t+60s Horizon)"]
        Policy --> K8s["Kubernetes Deployment / HPA"]
    end
```

## Active Production Model

Model artifacts and metadata are tracked in the MLflow Model Registry under `predictive-autoscaler` with the `@champion` alias ([models/champion_model_metadata.json](models/champion_model_metadata.json), [models/model_registry_manifest.yaml](models/model_registry_manifest.yaml)).

| Property | Value |
| :--- | :--- |
| Registered model | `predictive-autoscaler` (`@champion`, Production) |
| Algorithm | Tuned LightGBM Regressor (`learning_rate=0.03`, `n_estimators=200`, `max_depth=4`, `num_leaves=15`) |
| Prediction horizon | 60 seconds (`target_rps_60s`, 4 steps at 15s) |
| Validation MAE / RMSE | `2.2375 RPS` / `10.9783 RPS` |
| Validation R2 | `0.8239` |
| Mean scoring latency | `1.18 ms` (SLO budget: `<= 100 ms`) |
| Input features (15) | `request_rate`, `php_cpu_cores`, `p95_latency_seconds`, `php_memory_mb`, lag features (`rps_lag1/2`, `cpu_lag1/2`), rolling stats (`rps_roll_mean_30s/60s`, `rps_roll_std_60s`), deltas (`rps_delta`, `cpu_delta`), `hour`, `minute` |

## Quickstart (Docker Compose)

The Compose stack runs 7 services (9 containers total, including 3 horizontally scaled MLflow model serving replicas, Prometheus with Docker DNS service discovery, and auto-provisioned Grafana dashboards).

```bash
git clone https://github.com/oktavsm/predictive-autoscaling-mlops.git
cd predictive-autoscaling-mlops

cp .env.example .env
docker compose up -d --build --wait
docker compose ps
```

### Local Service Endpoints

| Service | URL | Notes |
| :--- | :--- | :--- |
| Grafana Observability | `http://localhost:3000/d/lk11-mlflow-observability` | Auto-provisioned Prometheus datasource and drift dashboard (credentials from `.env`) |
| Prometheus UI & Targets | `http://localhost:9090/targets` | Scrapes all 3 `mlflow-model-serve` replicas via `dns_sd_configs` and `mlops-inference-api` every 5s ([prometheus.yml](prometheus.yml)) |
| Streamlit Operations Console | `http://localhost:8501` | Cluster overview, workload injection, drift monitoring, and retraining controls |
| FastAPI Inference API | `http://localhost:8000/docs` | `/health`, `/predict`, `/monitoring/drift`, `/metrics` |
| MLflow Model Serve (3x) | `http://localhost:8081..8089/invocations` | Replicated pyfunc serving (`deploy.replicas: 3`) exposing `/ping`, `/invocations`, `/metrics` |
| MLflow Tracking & Registry | `http://localhost:5000` | Experiment runs and `@champion` / `@challenger` model versions |
| MinIO S3 Console / API | `http://localhost:9001` / `http://localhost:9000` | S3-compatible object storage for MLflow artifacts and DVC datasets |

### Smoke Test & 3-Replica Drift Simulation

```bash
# Check inference API health and prediction
curl -s http://localhost:8000/health
curl -s -X POST http://localhost:8000/predict \
  -H "Authorization: Bearer ${SERVICE_API_TOKEN:-local-compose-service-token}" \
  -H "Content-Type: application/json" \
  -d '{"request_rate": 28.5, "php_cpu_cores": 0.70, "p95_latency_seconds": 0.085, "php_memory_mb": 145.0}'

# Verify Prometheus target discovery (3/3 model replicas + inference API + prometheus)
curl -s http://localhost:9090/api/v1/targets

# Run two-phase workload simulation across all 3 replicas (normal baseline -> drift surge)
python3 scripts/simulate_lk11_workload.py --normal-seconds 45 --drift-seconds 45 --concurrency 6

# Stop services while preserving named volumes
docker compose down
```

## Local Development & Workflows

Python 3.12 is required. A preconfigured `.devcontainer` is included for GitHub Codespaces.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements-dev.txt

ruff check .
ruff format --check .
pytest -q
```

Common operational commands are wrapped in [Makefile](Makefile):

```bash
# Telemetry ingestion and feature engineering (requires Prometheus on localhost:9090)
make ingest              # Extract latest metrics window into data/raw/
make preprocess          # Build 15-feature + target_rps_60s matrix into data/processed/

# Data versioning with DVC (MinIO S3 remote)
make dvc-pull            # Fetch versioned datasets from remote storage
make dvc-status          # Check local vs remote dataset state

# Training, evaluation gate, and MLflow registry
make train               # Train multi-model candidates (train.py --all)
make eval-model          # Run SLO gate (MAE <= 5.0, RMSE <= 15.0, R2 >= 0.70, latency <= 100ms)
make register-staging    # Register verified candidate to MLflow Staging
make verify-model        # Verify serving readiness against 3 traffic profiles

# Ephemeral 3-node AWS K3s cluster lifecycle
make cluster-status      # Show EC2 node states and Cloudflare DNS status
make cluster-up          # Provision/start K3s cluster, sync DNS, and deploy workloads
make cluster-stop        # Stop EC2 instances while retaining EBS state
make cluster-backup      # Back up PostgreSQL, SQLite, and MinIO metadata
make cluster-destroy     # Tear down ephemeral AWS infrastructure
```

## CI/CD Pipelines

Two GitHub Actions workflows run automatically on pushes to `main` and `feat/**` as well as pull requests targeting `main`:

| Workflow | File | Stages |
| :--- | :--- | :--- |
| MLOps CI/CD Pipeline | [.github/workflows/mlops-ci.yaml](.github/workflows/mlops-ci.yaml) | Ruff lint & format check, telemetry data quality tests, preprocessing verification, multi-model training & serving readiness tests, and Docker Buildx image build check (`predictive-autoscaler:ci-latest`). |
| MLOps Automation Pipeline | [.github/workflows/mlops-automation.yaml](.github/workflows/mlops-automation.yaml) | Automated testing (`ruff` + `pytest`), deterministic dataset preparation & training (`train.py --all`), SLO threshold evaluation gate (`val_mae <= 5.0`, `val_rmse <= 15.0`, `val_r2 >= 0.70`, `latency <= 100 ms`), and automated MLflow Staging registration with artifact upload. |

## Repository Structure

```text
predictive-autoscaling-mlops/
├── .devcontainer/              # GitHub Codespaces & VS Code Dev Container configuration
├── .github/workflows/          # GitHub Actions CI/CD and automated training workflows
├── configs/                    # Shared service and dashboard configuration files
├── data/                       # DVC-tracked dataset pointers (raw.dvc, processed.dvc)
├── docker/                     # Custom Dockerfiles (dashboard, MinIO, MLflow)
├── docs/                       # Architecture, runbooks, benchmarks, and operational guides
├── infrastructure/
│   ├── demo/                   # Standalone frontend demo Compose stack
│   ├── docker/                 # Target Laravel + PostgreSQL + Redis Compose definition
│   ├── kubernetes/             # K3s manifests (Deployments, HPA, Services, CronJobs, Frontend)
│   └── monitoring/             # Prometheus rules, K8s and Compose Grafana provisioning/dashboards
├── models/                     # Champion model metadata and registry manifest
├── notebooks/                  # Exploratory data analysis and feature inspection notebooks
├── reports/                    # Evaluation gate, drift, SHAP explainability, and security reports
├── scripts/                    # AWS cluster automation, backup/restore, and workload simulators
├── src/
│   ├── dashboard/              # Streamlit operational control console
│   ├── data/                   # Dataset loaders, demo telemetry, and MinIO sync helpers
│   ├── features/               # Feature engineering pipeline modules
│   ├── inference/              # FastAPI inference engine (service.py) & MLflow serving server
│   ├── models/                 # Training, evaluation gate, registry seeding, and registration
│   ├── monitoring/             # PSI/KS drift detection, SHAP explainability, FinOps analysis
│   ├── pipeline/               # Continuous training and autonomous drift retraining jobs
│   ├── scaling/                # Predictive autoscaler controller and Kubernetes patcher
│   ├── ingest_data.py          # Prometheus query window extraction CLI
│   └── preprocess.py           # Feature matrix builder CLI
├── tests/                      # Unit, dataset, registry, and inference API test suite
├── workloads/                  # k6 traffic scenarios and load-generator daemon
├── docker-compose.yaml         # 7-service local MLOps and observability stack
├── prometheus.yml              # Prometheus scrape configuration with Docker DNS SD
├── Makefile                    # Automation targets for dev, MLOps, Compose, and K3s lifecycle
└── pyproject.toml              # Ruff and Pytest configuration
```

## Documentation

| Area | Guides |
| :--- | :--- |
| Architecture & Decisions | [Architecture](docs/ARCHITECTURE.md), [Architecture Decision Records](docs/DECISIONS.md), [Environment & Deployment Strategy](docs/ENVIRONMENT_AND_DEPLOYMENT_STRATEGY.md) |
| Data & Versioning | [Data Pipeline](docs/DATA_PIPELINE.md), [Ingestion & Preprocessing](docs/DATA_INGESTION_AND_PREPROCESSING.md), [DVC & MinIO Storage](docs/DATA_VERSIONING_DVC.md) |
| Modeling & Automation | [MLflow Experiment Tracking](docs/EXPERIMENT_TRACKING_MLFLOW.md), [Model Registry](docs/MODEL_REGISTRY.md), [CI/CD & CT Design](docs/CICD_DESIGN.md), [Autonomous Drift Retraining](docs/AUTONOMOUS_DRIFT_RETRAINING.md) |
| Serving & Observability | [Docker Compose Orchestration](docs/DOCKER_COMPOSE_ORCHESTRATION.md), [Kubernetes Predictive Autoscaling](docs/KUBERNETES_PREDICTIVE_AUTOSCALING.md), [Prometheus & Grafana Observability](docs/OBSERVABILITY_PROMETHEUS_GRAFANA.md), [Operations Dashboard Guide](docs/DASHBOARD_GUIDE.md) |
| Infrastructure & Benchmarks | [Infrastructure Setup](docs/SETUP_GUIDE.md), [Ephemeral AWS Cluster](docs/EPHEMERAL_CLUSTER.md), [Cloudflare & Caddy Setup](docs/CLOUDFLARE_DOMAIN_SETUP.md), [Workload Generation](docs/WORKLOAD_GENERATION.md), [HPA vs Predictive Benchmark](docs/BENCHMARK_HPA_VS_PREDICTIVE.md), [FinOps & Cost Efficiency](docs/FINOPS_DAN_COST_EFFICIENCY.md) |

## License

MIT License. See [LICENSE](LICENSE) for details.
