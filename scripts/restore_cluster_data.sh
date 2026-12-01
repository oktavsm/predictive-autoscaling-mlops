#!/usr/bin/env bash
# ==============================================================================
# Titip.In MLOps Platform — Automated Ephemeral Restore Engine
# Restores PostgreSQL, MLflow SQLite, Operations SQLite, and MinIO objects from
# AWS S3 (or local backups/latest) into a freshly provisioned K3s cluster.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
S3_BACKUP_BUCKET="${S3_BACKUP_BUCKET:-oktaavsm-ephemeral-backups-910107943410}"
S3_BACKUP_KEY="${S3_BACKUP_KEY:-mlops/ephemeral-latest.tar.gz}"

RESTORE_DIR=""
TMP_DIR=""
cleanup() {
  if [[ -n "${TMP_DIR}" && -d "${TMP_DIR}" ]]; then
    rm -rf "${TMP_DIR}"
  fi
}
trap cleanup EXIT

MINIO_KEY=""
MINIO_SECRET=""
CUSTOM_BUCKET=""
for envfile in "${REPO_ROOT}/.env.secrets" "${REPO_ROOT}/.env"; do
  if [[ -f "${envfile}" ]]; then
    k=$(grep -E '^AWS_ACCESS_KEY_ID=' "${envfile}" | cut -d'=' -f2- | tr -d '"' | tr -d "'" || true)
    s=$(grep -E '^AWS_SECRET_ACCESS_KEY=' "${envfile}" | cut -d'=' -f2- | tr -d '"' | tr -d "'" || true)
    b=$(grep -E '^AWS_BUCKET=' "${envfile}" | cut -d'=' -f2- | tr -d '"' | tr -d "'" || true)
    [[ -n "$k" ]] && MINIO_KEY="$k"
    [[ -n "$s" ]] && MINIO_SECRET="$s"
    [[ -n "$b" ]] && CUSTOM_BUCKET="$b"
  fi
done

aws_s3_real() {
  if [[ -n "${MINIO_KEY}" && "${AWS_ACCESS_KEY_ID:-}" == "${MINIO_KEY}" ]]; then
    env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN aws "$@"
  else
    aws "$@"
  fi
}

if aws_s3_real s3api head-object --bucket "${S3_BACKUP_BUCKET}" --key "${S3_BACKUP_KEY}" --region us-east-1 >/dev/null 2>&1; then
  TMP_DIR=$(mktemp -d -t mlops-restore-XXXXXX)
  echo "[RESTORE] Downloading backup from s3://${S3_BACKUP_BUCKET}/${S3_BACKUP_KEY}..."
  aws_s3_real s3 cp "s3://${S3_BACKUP_BUCKET}/${S3_BACKUP_KEY}" "${TMP_DIR}/bundle.tar.gz" --region us-east-1 >/dev/null
  tar -xzf "${TMP_DIR}/bundle.tar.gz" -C "${TMP_DIR}"
  RESTORE_DIR="${TMP_DIR}"
elif [[ -d "${REPO_ROOT}/backups/latest" ]]; then
  RESTORE_DIR="${REPO_ROOT}/backups/latest"
  echo "[RESTORE] Using local backup: ${RESTORE_DIR}"
else
  echo "[!] No S3 or local backup found; skipping data restore."
  exit 0
fi

echo "[1/4] Restoring PostgreSQL (titipin_db)..."
if [[ -s "${RESTORE_DIR}/titipin_db.sql" ]]; then
  ssh cp "kubectl -n titipin exec -i postgres-0 -- psql -U titipin_user -d titipin_db -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'" >/dev/null || true
  ssh cp "kubectl -n titipin exec -i postgres-0 -- psql -U titipin_user -d titipin_db" < "${RESTORE_DIR}/titipin_db.sql" >/dev/null
  echo "  [+] PostgreSQL restored."
fi

echo "[2/4] Restoring MinIO buckets (datasets, reference, and MLflow artifacts)..."
if [[ -d "${RESTORE_DIR}/minio" && -n "${MINIO_KEY}" && -n "${MINIO_SECRET}" ]]; then
  (
    export AWS_ACCESS_KEY_ID="${MINIO_KEY}"
    export AWS_SECRET_ACCESS_KEY="${MINIO_SECRET}"
    export AWS_DEFAULT_REGION="us-east-1"
    BUCKETS=(mlops-dvc mlflow titipin)
    if [[ -n "${CUSTOM_BUCKET}" && "${CUSTOM_BUCKET}" != "titipin" && "${CUSTOM_BUCKET}" != "mlops-dvc" && "${CUSTOM_BUCKET}" != "mlflow" ]]; then
      BUCKETS+=("${CUSTOM_BUCKET}")
    fi
    for b in "${BUCKETS[@]}"; do
      if [[ -d "${RESTORE_DIR}/minio/${b}" ]] && [[ -n "$(ls -A "${RESTORE_DIR}/minio/${b}" 2>/dev/null)" ]]; then
        aws --endpoint-url https://storage.titipin.me s3 mb "s3://${b}" >/dev/null 2>&1 || true
        aws --endpoint-url https://storage.titipin.me s3 sync "${RESTORE_DIR}/minio/${b}/" "s3://${b}/" >/dev/null 2>&1 || true
      fi
    done
  )
  echo "  [+] MinIO objects restored."
fi

echo "[3/4] Restoring MLflow SQLite..."
if [[ -s "${RESTORE_DIR}/mlflow.db" ]]; then
  ssh cp "kubectl -n mlops exec -i deployment/mlops-mlflow -c mlflow-server -- sh -c 'cat > /var/lib/mlflow/mlflow.db'" < "${RESTORE_DIR}/mlflow.db"
  ssh cp "kubectl -n mlops rollout restart deployment/mlops-mlflow && kubectl -n mlops rollout status deployment/mlops-mlflow --timeout=180s" >/dev/null || true
  echo "  [+] mlflow.db restored and MLflow restarted."
fi

echo "[4/4] Restoring Operations SQLite & active reference, then restarting inference..."
if [[ -s "${RESTORE_DIR}/operations.sqlite" ]]; then
  ssh cp "kubectl -n mlops exec -i deployment/mlops-inference -c inference-api -- sh -c 'cat > /var/lib/mlops/operations.sqlite'" < "${RESTORE_DIR}/operations.sqlite"
  echo "  [+] operations.sqlite restored."
fi
if [[ -s "${RESTORE_DIR}/active_reference.csv" ]]; then
  ssh cp "kubectl -n mlops exec -i deployment/mlops-inference -c inference-api -- sh -c 'cat > /var/lib/mlops/active_reference.csv'" < "${RESTORE_DIR}/active_reference.csv"
  echo "  [+] active_reference.csv restored."
fi
ssh cp "kubectl -n mlops rollout restart deployment/mlops-inference && kubectl -n mlops rollout status deployment/mlops-inference --timeout=180s" >/dev/null || true
echo "  [+] mlops-inference restarted with restored @champion & reference."

echo "[SUCCESS] MLOps cluster state restore complete!"
