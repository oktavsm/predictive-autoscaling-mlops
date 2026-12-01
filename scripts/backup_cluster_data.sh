#!/usr/bin/env bash
# ==============================================================================
# Titip.In MLOps Platform — Automated Backup Engine (Local + AWS S3 Ephemeral)
# Backs up PostgreSQL, MLflow SQLite, Operations SQLite, and MinIO bucket objects
# to local backups/ AND s3://oktaavsm-ephemeral-backups-910107943410/mlops/.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_DIR="${REPO_ROOT}/backups/${TIMESTAMP}"
S3_BACKUP_BUCKET="${S3_BACKUP_BUCKET:-oktaavsm-ephemeral-backups-910107943410}"
S3_BACKUP_KEY="${S3_BACKUP_KEY:-mlops/ephemeral-latest.tar.gz}"

mkdir -p "${BACKUP_DIR}/minio"

echo "======================================================================"
echo "[BACKUP] Backing up Titip.In MLOps Cluster Data"
echo "  Target Local Directory: ${BACKUP_DIR}"
echo "======================================================================"

echo "[1/5] Dumping PostgreSQL database (titipin_db)..."
ssh cp "kubectl -n titipin exec postgres-0 -- pg_dump -U titipin_user titipin_db" > "${BACKUP_DIR}/titipin_db.sql"
if [[ ! -s "${BACKUP_DIR}/titipin_db.sql" ]]; then
  echo "[-] ERROR: PostgreSQL dump is empty!" >&2
  exit 1
fi
echo "  [+] Saved PostgreSQL dump ($(du -h "${BACKUP_DIR}/titipin_db.sql" | cut -f1))"

echo "[2/5] Backing up Operations SQLite state and adaptive drift reference..."
ssh cp "kubectl -n mlops exec deployment/mlops-inference -c inference-api -- cat /var/lib/mlops/operations.sqlite" > "${BACKUP_DIR}/operations.sqlite"
echo "  [+] Saved operations.sqlite ($(du -h "${BACKUP_DIR}/operations.sqlite" | cut -f1))"
ssh cp "kubectl -n mlops exec deployment/mlops-inference -c inference-api -- sh -c 'test -s /var/lib/mlops/active_reference.csv && cat /var/lib/mlops/active_reference.csv'" > "${BACKUP_DIR}/active_reference.csv" 2>/dev/null || rm -f "${BACKUP_DIR}/active_reference.csv"
if [[ -s "${BACKUP_DIR}/active_reference.csv" ]]; then
  echo "  [+] Saved active_reference.csv ($(du -h "${BACKUP_DIR}/active_reference.csv" | cut -f1))"
fi

echo "[3/5] Backing up MLflow SQLite registry & tracking database..."
ssh cp "kubectl -n mlops exec deployment/mlops-mlflow -c mlflow-server -- cat /var/lib/mlflow/mlflow.db" > "${BACKUP_DIR}/mlflow.db"
echo "  [+] Saved mlflow.db ($(du -h "${BACKUP_DIR}/mlflow.db" | cut -f1))"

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

echo "[4/5] Syncing MinIO buckets (mlops-dvc, mlflow, titipin)..."
if [[ -n "${MINIO_KEY}" && -n "${MINIO_SECRET}" ]]; then
  (
    export AWS_ACCESS_KEY_ID="${MINIO_KEY}"
    export AWS_SECRET_ACCESS_KEY="${MINIO_SECRET}"
    export AWS_DEFAULT_REGION="us-east-1"
    BUCKETS=(mlops-dvc mlflow titipin)
    if [[ -n "${CUSTOM_BUCKET}" && "${CUSTOM_BUCKET}" != "titipin" && "${CUSTOM_BUCKET}" != "mlops-dvc" && "${CUSTOM_BUCKET}" != "mlflow" ]]; then
      BUCKETS+=("${CUSTOM_BUCKET}")
    fi
    for b in "${BUCKETS[@]}"; do
      mkdir -p "${BACKUP_DIR}/minio/${b}"
      aws --endpoint-url https://storage.titipin.me s3 sync "s3://${b}/" "${BACKUP_DIR}/minio/${b}/" >/dev/null 2>&1 || true
    done
    aws --endpoint-url https://storage.titipin.me s3 ls s3://mlops-dvc/ --recursive > "${BACKUP_DIR}/minio_mlops_dvc_manifest.txt" 2>/dev/null || true
    aws --endpoint-url https://storage.titipin.me s3 ls s3://mlflow/ --recursive > "${BACKUP_DIR}/minio_mlflow_manifest.txt" 2>/dev/null || true
  )
  echo "  [+] MinIO objects synced ($(du -sh "${BACKUP_DIR}/minio" | cut -f1))."
else
  echo "  [!] Skipping MinIO sync (credentials not found in .env/.env.secrets)."
fi

rm -f "${REPO_ROOT}/backups/latest"
ln -sf "${BACKUP_DIR}" "${REPO_ROOT}/backups/latest"

echo "[5/5] Uploading ephemeral snapshot to AWS S3..."
ARCHIVE_PATH="${REPO_ROOT}/backups/ephemeral-latest.tar.gz"
TMP_ARCHIVE=$(mktemp -t mlops-backup-XXXXXX.tar.gz)
tar -czf "${TMP_ARCHIVE}" -C "${BACKUP_DIR}" .
if [[ -n "${MINIO_KEY}" && "${AWS_ACCESS_KEY_ID:-}" == "${MINIO_KEY}" ]]; then
  env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN \
    aws s3 cp "${TMP_ARCHIVE}" "s3://${S3_BACKUP_BUCKET}/${S3_BACKUP_KEY}" --region us-east-1 >/dev/null
else
  aws s3 cp "${TMP_ARCHIVE}" "s3://${S3_BACKUP_BUCKET}/${S3_BACKUP_KEY}" --region us-east-1 >/dev/null
fi
mv "${TMP_ARCHIVE}" "${ARCHIVE_PATH}"
echo "  [+] Uploaded to s3://${S3_BACKUP_BUCKET}/${S3_BACKUP_KEY} ($(du -h "${ARCHIVE_PATH}" | cut -f1))"

echo "======================================================================"
echo "[SUCCESS] BACKUP COMPLETED SUCCESSFULLY!"
echo "   Local : ${BACKUP_DIR}"
echo "   S3    : s3://${S3_BACKUP_BUCKET}/${S3_BACKUP_KEY}"
echo "======================================================================"
