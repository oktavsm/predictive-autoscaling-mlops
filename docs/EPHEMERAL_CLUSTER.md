# Ephemeral AWS K3s Cluster Lifecycle (`0 GB EBS` Saat Idle)

Cluster K3s 3-node (`control-plane` `50 GB`, `worker-1` `20 GB`, `worker-2` `20 GB` = **90 GB EBS**, `~$7.20/bulan` jika tetap tersimpan) sekarang mendukung mode **ephemeral penuh**: buat ulang dari nol + restore data otomatis dari S3 saat butuh, dan hapus total saat sedang jeda lama.

Bucket backup private S3 (`us-east-1`):
`s3://oktaavsm-ephemeral-backups-910107943410/mlops/ephemeral-latest.tar.gz`

---

## Perintah Utama

| Aksi | Perintah | Keterangan |
| :--- | :--- | :--- |
| **Nyalakan dari nol (Ephemeral)** | `make cluster-up` | Buat 3 EC2 baru, bootstrap K3s, deploy workloads + Caddy, lalu restore PostgreSQL, `operations.sqlite`, `mlflow.db`, & seluruh bucket MinIO dari S3. *(Estimasi ~6–10 menit)* |
| **Matikan sementara (saat minggu aktif demo)** | `make cluster-stop` | Hentikan instance tanpa menghapus EBS (boot cepat ~1–2 menit saat `make cluster-start`). |
| **Hapus total (0 biaya EBS)** | `./scripts/manage_cluster.sh destroy --yes` | Otomatis menjalankan `backup_cluster_data.sh` ke lokal & S3 dulu, baru men-**terminate** 3 instance + 90 GB EBS. |
| **Backup manual** | `make cluster-backup` | Dump PostgreSQL, SQLite, & sinkronkan bucket MinIO (`mlops-dvc`, `mlflow`, `titipin`) ke lokal & S3. |
| **Restore manual** | `make cluster-restore` | Pulihkan data dari S3 / `backups/latest` ke cluster aktif. |

---

## Penanganan Kegagalan & Recovery

1. **Jika `destroy` gagal di tahap backup:**
   - `manage_cluster.sh destroy` **sengaja membatalkan penghapusan instance** agar data terbaru tidak hilang. Periksa kesehatan pod (`make cluster-pods`), perbaiki lalu ulangi `destroy` — atau paksa hapus dengan `--no-backup` hanya jika yakin backup terakhir di S3 sudah cukup.
2. **Jika `make cluster-up` gagal di tengah provisioning / bootstrap:**
   - Bersihkan node setengah jadi tanpa menimpa backup S3:
     ```bash
     ./scripts/manage_cluster.sh destroy --yes --no-backup
     ```
   - Periksa koneksi `cp-bcc` (`ssh cp-bcc echo ok`) dan kuota EC2/EIP, lalu jalankan ulang `make cluster-up`.
3. **Verifikasi 0 biaya EBS setelah `destroy`:**
   ```bash
   aws-ec2-all --all
   aws-audit
   ```
