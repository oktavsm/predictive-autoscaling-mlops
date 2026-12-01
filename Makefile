.PHONY: help venv install check lint test port-forward kill-pf workload-spike workload-sequence ingest preprocess auto-ingest auto-ingest-24h preview dvc-push dvc-pull dvc-status sync-data minio-console train mlflow-ui security-scan xai-audit demo-spike demo-live clean latex-build latex-run latex-watch latex-docker-build latex-docker-run latex-clean latex-clean-deps cluster-status cluster-up cluster-start cluster-stop cluster-backup cluster-restore cluster-destroy cluster-sync-dns cluster-ssh-cp cluster-ssh-w1 cluster-ssh-w2 cluster-nodes cluster-pods

PYTHON ?= python3
VENV ?= .venv
BIN = $(VENV)/bin

help:
	@echo ""
	@echo "================================================================="
	@echo " Predictive Autoscaling MLOps — Automation Makefile"
	@echo "================================================================="
	@echo ""
	@echo "Environment & Setup:"
	@echo "  make venv               Create Python virtual environment (.venv)"
	@echo "  make install            Install all dependencies (runtime + dev: pandas, pytest, etc.)"
	@echo ""
	@echo "Code Quality & Tests:"
	@echo "  make lint               Run Ruff linter"
	@echo "  make test               Run Pytest automated quality gates"
	@echo "  make check              Run both linting and quality gate tests"
	@echo ""
	@echo "Telemetry & Ingestion Pipeline:"
	@echo "  make port-forward       Start background tunnel to Prometheus (9090)"
	@echo "  make kill-pf            Stop the background Prometheus tunnel"
	@echo "  make ingest             Run data ingestion (last 15 minutes)"
	@echo "  make preprocess         Clean and feature-engineer latest raw data"
	@echo "  make auto-ingest        End-to-End: Ingest (60m), preprocess, and push to MinIO DVC"
	@echo "  make auto-ingest-24h    End-to-End: Ingest (24h), preprocess, and push to MinIO DVC"
	@echo "  make preview            Print structured preview of latest processed data"
	@echo ""
	@echo "Data Versioning with DVC & MinIO S3:"
	@echo "  make dvc-push           Push tracked datasets to MinIO S3 remote"
	@echo "  make dvc-pull           Pull latest datasets from MinIO S3 remote"
	@echo "  make dvc-status         Check DVC data status vs remote storage"
	@echo "  make dvc-diff           Inspect dataset changes and lineage diffs"
	@echo "  make minio-console      Tunnel MinIO Web UI to http://localhost:9001"
	@echo ""
	@echo "Experiment Tracking & Modeling (MLflow):"
	@echo "  make train              Train candidate forecasting models and log to MLflow"
	@echo "  make mlflow-ui          Start MLflow Tracking UI on http://localhost:5000"
	@echo ""
	@echo "Workload Generation & Live Demonstration (k6):"
	@echo "  make workload-spike     Run quick 6-minute spike scenario (HPA scale-up)"
	@echo "  make workload-sequence  Run full multi-scenario sequence (~70m)"
	@echo "  make demo-spike         Run live demo traffic spike with automated monitoring"
	@echo "  make demo-live          Start step-by-step interactive live demo walkthrough"
	@echo ""
	@echo "AWS K3s Cluster Lifecycle & Operations:"
	@echo "  make cluster-status     Show live AWS EC2 instances & Cloudflare DNS status"
	@echo "  make cluster-start      Start AWS EC2 instances, sync DNS, SSH config, & wait for K3s"
	@echo "  make cluster-stop       Stop AWS EC2 instances safely (zero idle compute billing)"
	@echo "  make cluster-backup     Backup PostgreSQL, SQLite, and MinIO S3 metadata to backups/"
	@echo "  make cluster-sync-dns   Sync Cloudflare DNS records to active Control Plane IP"
	@echo "  make cluster-ssh-cp     SSH connect to Control Plane VM (via jump proxy)"
	@echo "  make cluster-ssh-w1     SSH connect to Worker 1 VM (via jump proxy)"
	@echo "  make cluster-ssh-w2     SSH connect to Worker 2 VM (via jump proxy)"
	@echo "  make cluster-nodes      Show K3s cluster nodes and condition"
	@echo "  make cluster-pods       Show all running pods across all namespaces"
	@echo ""
	@echo "Maintenance:"
	@echo "  make clean              Remove caches and temporary files"
	@echo ""
	@echo "LaTeX Proposal Skripsi (docs/metopen/proposal-skripsi-latex):"
	@echo "  make latex-build        Compile LaTeX proposal to PDF"
	@echo "  make latex-watch        Auto-compile proposal on save (terminal watch mode)"
	@echo "  make latex-docker-build Build isolated LaTeX DevContainer/Docker image"
	@echo "  make latex-docker-run   Compile LaTeX proposal inside Docker container"
	@echo "  make latex-clean        Clean LaTeX auxiliary build artifacts"
	@echo "  make latex-clean-deps   Clean LaTeX Docker image & dependencies"
	@echo "================================================================="

$(VENV)/bin/activate:
	@echo ">>> Creating virtual environment in $(VENV)..."
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip

venv: $(VENV)/bin/activate

install: venv
	@echo ">>> Installing dependencies from requirements-dev.txt..."
	$(BIN)/pip install -r requirements-dev.txt
	@echo ">>> All dependencies (pandas, requests, pytest, ruff, etc.) successfully installed!"

lint: venv
	$(BIN)/ruff check .

test: venv
	$(BIN)/pytest -v tests/

check: lint test

port-forward:
	@echo ">>> Opening port-forward to Prometheus on port 9090..."
	@kubectl port-forward -n monitoring svc/monitoring-kube-prometheus-prometheus 9090:9090 &
	@sleep 2
	@echo ">>> Tunnel active on http://127.0.0.1:9090"

kill-pf:
	@echo ">>> Killing any active Prometheus port-forward processes..."
	@pkill -f "port-forward.*9090" 2>/dev/null || true
	@echo ">>> Done."

workload-spike:
	@bash -c "source .env.k6 2>/dev/null || true; k6 run workloads/k6/scenarios/spike.js"

workload-sequence:
	@bash scripts/run_workload_sequence.sh

ingest: venv
	$(BIN)/python src/ingest_data.py --minutes 15

preprocess: venv
	$(BIN)/python src/preprocess.py

auto-ingest: venv
	@$(BIN)/python src/pipeline/auto_ingest_and_version.py --minutes 60

auto-ingest-24h: venv
	@$(BIN)/python src/pipeline/auto_ingest_and_version.py --minutes 1440

preview: venv
	@$(BIN)/python -c "import pandas as pd, pathlib as p; files = list(p.Path('data/processed').glob('*.csv')); f = max(files, key=lambda x: x.stat().st_mtime) if files else None; df = pd.read_csv(f, index_col='timestamp') if f else None; print(f'=== DATASET PROCESSED: {f.name} ===\nDimensi: {len(df)} baris x {len(df.columns)} kolom\n' + df[['request_rate', 'php_cpu_cores', 'replicas', 'rps_lag1', 'rps_roll_mean_60s', 'target_rps_60s']].tail(8).to_string()) if df is not None else print('Belum ada file di data/processed/.')"

dvc-push: venv
	@echo ">>> Pushing tracked datasets to MinIO S3 (storage.titipin.me/mlops-dvc)..."
	@$(BIN)/python src/data/minio_sync.py --push-latest
	@AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required $(BIN)/dvc push 2>/dev/null || true

dvc-pull: venv
	@echo ">>> Pulling datasets from MinIO S3 (storage.titipin.me/mlops-dvc)..."
	@$(BIN)/python src/data/minio_sync.py --pull
	@AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required $(BIN)/dvc pull 2>/dev/null || true

sync-data: dvc-pull

dvc-status: venv
	@$(BIN)/python src/data/minio_sync.py --status
	@AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required $(BIN)/dvc status 2>/dev/null || true

dvc-diff: venv
	@$(BIN)/dvc diff

minio-console:
	@echo ">>> Membuka tunnel port-forward ke MinIO Web Console..."
	@echo ">>> Akses Browser -> http://127.0.0.1:9001"
	@echo ">>> Kredensial    -> Gunakan MINIO_ROOT_USER & MINIO_ROOT_PASSWORD dari .env.secrets"
	@echo ">>> Tekan Ctrl+C untuk menutup tunnel."
	@kubectl port-forward -n titipin svc/minio 9001:9001

train: venv
	@$(BIN)/python src/models/train.py --all

register: venv
	@$(BIN)/python src/models/register_model.py

sync-manifest: venv
	@$(BIN)/python src/models/register_model.py --sync-manifest

verify-model: venv
	@$(BIN)/python src/models/register_model.py --verify-only

eval-model: venv
	@$(BIN)/python src/models/evaluate_and_register.py --eval-only

register-staging: venv
	@$(BIN)/python src/models/evaluate_and_register.py --register-staging

mlflow-ui: venv
	@echo ">>> Membuka MLflow Tracking UI pada http://127.0.0.1:5000..."
	@echo ">>> Tekan Ctrl+C untuk menutup server UI."
	@$(BIN)/mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5000

compose-build:
	@docker compose build

compose-up:
	@docker compose up -d

compose-down:
	@docker compose down

compose-ps:
	@docker compose ps

k8s-apply:
	@echo ">>> Deploying MLOps infrastructure & predictive autoscaler to Kubernetes cluster..."
	@kubectl apply -k infrastructure/kubernetes/mlops/

k8s-status:
	@echo ">>> Status of resources in 'mlops' namespace:"
	@kubectl get all,servicemonitors -n mlops

k8s-logs:
	@echo ">>> Streaming logs from predictive-scaler controller in 'mlops' namespace..."
	@kubectl logs -n mlops deploy/mlops-inference -c predictive-scaler -f

k8s-dashboard:
	@echo ">>> Forwarding Streamlit dashboard to http://127.0.0.1:8501..."
	@kubectl port-forward -n mlops svc/mlops-dashboard-svc 8501:8501

k8s-inference:
	@echo ">>> Forwarding inference API to http://127.0.0.1:8000..."
	@kubectl port-forward -n mlops svc/mlops-inference-svc 8000:8000

grafana-dashboard:
	@echo ">>> Forwarding Grafana Observability Dashboard to http://127.0.0.1:3000..."
	@kubectl port-forward -n monitoring svc/monitoring-grafana 3000:80

prometheus-ui:
	@echo ">>> Forwarding Prometheus Server to http://127.0.0.1:9090..."
	@kubectl port-forward -n monitoring svc/monitoring-kube-prometheus-prometheus 9090:9090

drift-check: venv
	@echo ">>> Running Data Drift Detection (PSI & KS-Test)..."
	@$(BIN)/python src/monitoring/drift_detector.py

continuous-training: venv
	@echo ">>> Executing Continuous Training (CT) Pipeline..."
	@$(BIN)/python src/pipeline/continuous_training.py

cronjob-status:
	@echo ">>> Checking Continuous Training CronJobs in 'mlops' namespace:"
	@kubectl get cronjobs,jobs -n mlops


security-scan:
	@echo ">>> Running Container Security Audit (Trivy) on docker image..."
	@bash scripts/security_scan.sh oktaavsm/predictive-autoscaler:latest

xai-audit: venv
	@echo ">>> Running AI Governance & XAI Explainability Audit (SHAP)..."
	@$(BIN)/python src/monitoring/explainability.py

demo-spike:
	@echo ">>> Running Live Demo Traffic Spike Scenario (k6)..."
	@bash scripts/demo_traffic_spike.sh

demo-live:
	@echo ">>> Starting Interactive Live Demonstration Guide..."
	@bash scripts/demo_live.sh

# =============================================================================
# AWS K3s Cluster Power & Lifecycle Operations
# =============================================================================
cluster-status:
	@bash scripts/manage_cluster.sh status

cluster-up:
	@bash scripts/manage_cluster.sh up

cluster-start:
	@bash scripts/manage_cluster.sh start

cluster-stop:
	@bash scripts/manage_cluster.sh stop

cluster-backup:
	@bash scripts/backup_cluster_data.sh

cluster-restore:
	@bash scripts/restore_cluster_data.sh

cluster-destroy:
	@bash scripts/manage_cluster.sh destroy

cluster-sync-dns:
	@bash scripts/cloudflare_dns_sync.sh

cluster-ssh-cp:
	@ssh cp

cluster-ssh-w1:
	@ssh w1

cluster-ssh-w2:
	@ssh w2

cluster-nodes:
	@ssh cp "kubectl get nodes -o wide"

cluster-pods:
	@ssh cp "kubectl get pods -A"

clean:
	rm -rf .pytest_cache .ruff_cache
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	@echo ">>> Cache cleaned."

# -----------------------------------------------------------------------------
# LaTeX Proposal Skripsi Targets
# -----------------------------------------------------------------------------
latex-build:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex build

latex-run:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex run

latex-watch:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex watch

latex-docker-build:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex docker-build

latex-docker-run:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex docker-run

latex-clean:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex clean

latex-clean-deps:
	@$(MAKE) -C docs/metopen/proposal-skripsi-latex clean-deps

