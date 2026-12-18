"""Finish interrupted Phase 5 fault observations without replacing the original matrix."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import cluster


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output path; previous evidence is preserved")
    original = cluster.ROOT / "benchmarks/results/phase-5-cluster.json"
    base = json.loads(original.read_text(encoding="utf-8"))
    for relative, digest in base["source_sha256"].items():
        source = cluster.ROOT / relative.replace("\\", "/")
        assert hashlib.sha256(source.read_bytes()).hexdigest() == digest, relative
    cluster.guard()
    snapshot = {
        "note": "Unmeasured interrupted setup; not counted as a completed trial",
        "logs": cluster.compose("logs", "--no-color", "--tail", "40"),
    }
    try:
        interrupted_jobs = cluster.request("/v1/jobs?limit=200")
        snapshot.update(
            jobs=interrupted_jobs,
            workers=cluster.request("/v1/workers"),
            attempts={
                job["id"]: cluster.request(f"/v1/jobs/{job['id']}/attempts")
                for job in interrupted_jobs
            },
        )
    except OSError as error:
        snapshot["snapshot_error"] = repr(error)
    evidence = {
        "scope": "remaining two fresh-cluster worker-kill trials after process interruption",
        "resumed_utc": datetime.now(UTC).isoformat(),
        "base_artifact": original.name,
        "base_sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
        "source_sha256": base["source_sha256"],
        "interrupted_lab_snapshot": snapshot,
        "trials": [],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save():
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")

    save()
    try:
        for number in (1, 2):
            payload = [
                {
                    "kind": "training",
                    "parameters": {"samples": 8192, "epochs": 100, "seed": 100 + number},
                    "resources": {"cpu": 1, "memory_mb": 256},
                    "max_attempts": 3,
                }
            ]
            row = cluster.trial("fifo", "worker_kill", payload, number, True)
            row["resumed_session"] = True
            evidence["trials"].append(row)
            save()
            print(json.dumps({k: row[k] for k in ("trial", "scenario", "status")}), flush=True)
            if row["status"] != "complete":
                raise SystemExit("Failure retained; inspect evidence before proceeding")
    finally:
        if cluster.CLUSTER_ENV is not None:
            cluster.guard()
            cluster.compose("down", "--timeout", "90", env=cluster.CLUSTER_ENV)


if __name__ == "__main__":
    main()
