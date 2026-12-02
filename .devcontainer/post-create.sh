#!/usr/bin/env bash
set -euo pipefail

python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt

if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
fi

mkdir -p data/processed
if [ ! -f data/processed/metrics_demo_processed.csv ] && [ -f src/data/demo_metrics.csv ]; then
  python src/preprocess.py \
    --input src/data/demo_metrics.csv \
    --output data/processed/metrics_demo_processed.csv
fi

echo "Codespace ready. Quick commands:"
echo "  ruff check . && pytest -q"
echo "  docker compose up -d --build --wait"
echo "  python3 scripts/simulate_lk11_workload.py --normal-seconds 45 --drift-seconds 45 --concurrency 6"
