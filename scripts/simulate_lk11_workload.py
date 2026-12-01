#!/usr/bin/env python3
"""
LK-11 Workload Simulation Script for 3-Replica MLflow Model Serving
==================================================================
Sends two-phase synthetic traffic (Phase 1: Normal Baseline, Phase 2: Anomalous
Drift Surge) distributed across all 3 horizontally scaled MLflow model serving
replicas so Prometheus and Grafana record live latency, throughput, CPU/RAM,
prediction score trends, and data drift transitions.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import subprocess
import time
import urllib.request
from collections import Counter
from typing import Dict, List, Tuple


def discover_replica_urls() -> List[str]:
    """Discover published host ports for all running mlflow-model-serve replicas."""
    out = subprocess.check_output(
        ["docker", "compose", "ps", "--format", "json", "mlflow-model-serve"],
        text=True,
    )
    urls: List[str] = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        for pub in item.get("Publishers", []):
            port = pub.get("PublishedPort")
            if port:
                urls.append(f"http://127.0.0.1:{port}/invocations")
                break
    return sorted(set(urls))


def build_payload(phase: str, rng: random.Random) -> Dict[str, object]:
    """Build a 15-feature dataframe_records payload matching LK-10 contract."""
    if phase == "normal":
        req = round(rng.uniform(10.0, 32.0), 2)
        cpu = round(req * 0.015 + rng.uniform(0.02, 0.08), 3)
        p95 = round(rng.uniform(0.035, 0.140), 4)
        mem = round(rng.uniform(65.0, 95.0), 2)
    else:
        req = round(rng.uniform(82.0, 118.0), 2)
        cpu = round(rng.uniform(1.15, 1.85), 3)
        p95 = round(rng.uniform(0.320, 0.580), 4)
        mem = round(rng.uniform(185.0, 240.0), 2)

    return {
        "dataframe_records": [
            {
                "request_rate": req,
                "php_cpu_cores": cpu,
                "p95_latency_seconds": p95,
                "php_memory_mb": mem,
                "rps_lag1": round(max(1.0, req * rng.uniform(0.88, 1.05)), 2),
                "rps_lag2": round(max(1.0, req * rng.uniform(0.80, 1.02)), 2),
                "cpu_lag1": round(max(0.05, cpu * 0.92), 3),
                "cpu_lag2": round(max(0.05, cpu * 0.85), 3),
                "rps_roll_mean_30s": round(req * 0.95, 2),
                "rps_roll_mean_60s": round(req * 0.90, 2),
                "rps_roll_std_60s": round(rng.uniform(1.5, 6.5), 2),
                "rps_delta": round(req * 0.12, 2),
                "cpu_delta": round(cpu * 0.10, 3),
                "hour": 14.0,
                "minute": float(rng.randint(0, 59)),
            }
        ]
    }


def send_one(url: str, payload: Dict[str, object]) -> Tuple[int, str, float, float]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        replica = resp.headers.get("X-Replica-Id", url)
        pred = float(body["predictions"][0])
        return resp.status, replica, pred, (time.perf_counter() - t0) * 1000.0


def run_phase(
    name: str, urls: List[str], duration_s: int, concurrency: int, seed: int
) -> Dict[str, object]:
    rng = random.Random(seed)
    replica_counts: Counter[str] = Counter()
    latencies: List[float] = []
    preds: List[float] = []
    errors = 0
    idx = 0
    end_at = time.monotonic() + duration_s

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        while time.monotonic() < end_at:
            futs = []
            for _ in range(concurrency):
                url = urls[idx % len(urls)]
                idx += 1
                futs.append(pool.submit(send_one, url, build_payload(name, rng)))
            for f in concurrent.futures.as_completed(futs):
                try:
                    status, replica, pred, lat_ms = f.result()
                    if status == 200:
                        replica_counts[replica] += 1
                        latencies.append(lat_ms)
                        preds.append(pred)
                    else:
                        errors += 1
                except Exception:
                    errors += 1
            time.sleep(0.18)

    return {
        "phase": name,
        "total_requests": sum(replica_counts.values()),
        "errors": errors,
        "replica_distribution": dict(replica_counts),
        "mean_latency_ms": round(sum(latencies) / max(1, len(latencies)), 2),
        "mean_prediction_rps": round(sum(preds) / max(1, len(preds)), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="LK-11 3-Replica Workload Simulator")
    parser.add_argument("--normal-seconds", type=int, default=45)
    parser.add_argument("--drift-seconds", type=int, default=45)
    parser.add_argument("--concurrency", type=int, default=6)
    args = parser.parse_args()

    urls = discover_replica_urls()
    if len(urls) < 3:
        raise SystemExit(f"Expected 3 mlflow-model-serve replicas, found: {urls}")
    print(f"Discovered {len(urls)} replica endpoints: {urls}", flush=True)

    res_normal = run_phase("normal", urls, args.normal_seconds, args.concurrency, seed=42)
    print("PHASE 1 (NORMAL):", json.dumps(res_normal), flush=True)

    res_drift = run_phase("drift", urls, args.drift_seconds, args.concurrency, seed=99)
    print("PHASE 2 (DRIFT):", json.dumps(res_drift), flush=True)


if __name__ == "__main__":
    main()
