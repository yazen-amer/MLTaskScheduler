"""Real dedicated-child startup comparison; includes worker-preparation cost separately."""

import argparse
import json
import platform
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from mlscheduler.execution import JobProcess, prepare_execution


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output path; prior observations are never overwritten")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    evidence = {
        "scope": "dedicated real CPU children, no DB/HTTP; same two payloads per trial",
        "python": platform.python_version(),
        "order": ["spawn", "forkserver"],
        "limitations": "sequential method blocks; OS cache/order not randomized; no production SLO",
        "methods": [],
    }
    for method in ("spawn", "forkserver"):
        begin = monotonic()
        prepare_execution(method)
        item = {"method": method, "worker_preparation_seconds": monotonic() - begin, "trials": []}
        for trial in range(3):
            begin = monotonic()
            jobs = []
            for kind, params in [
                ("inference", {"batch_size": 32, "iterations": 10, "seed": trial}),
                ("training", {"samples": 512, "epochs": 5, "seed": trial}),
            ]:
                payload = {
                    "id": str(uuid4()),
                    "assignment_token": str(uuid4()),
                    "kind": kind,
                    "parameters": params,
                    "cpu": 1,
                    "memory_mb": 256,
                    "gpu": 0,
                    "priority": 0,
                }
                jobs.append(JobProcess(payload, start_method=method))
            rows = []
            try:
                while jobs:
                    for task in list(jobs):
                        task.collect(150)
                        if task.completion is not None:
                            report = task.completion.copy()
                            report.pop("assignment_token", None)
                            elapsed = monotonic() - task.started
                            rows.append(
                                {
                                    "kind": task.job["kind"],
                                    "parent_lifetime_seconds": elapsed,
                                    "completion": report,
                                }
                            )
                            task.close()
                            jobs.remove(task)
                    sleep(0.02)
                item["trials"].append(
                    {"trial": trial, "pair_wall_seconds": monotonic() - begin, "jobs": rows}
                )
                assert all(r["completion"]["outcome"] == "succeeded" for r in rows)
            finally:
                for task in jobs:
                    task.close()
            print(method, trial, item["trials"][-1]["pair_wall_seconds"], flush=True)
        evidence["methods"].append(item)
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    for a, b in zip(
        evidence["methods"][0]["trials"], evidence["methods"][1]["trials"], strict=True
    ):
        for kind in ("inference", "training"):
            left = next(r["completion"]["result"] for r in a["jobs"] if r["kind"] == kind)
            right = next(r["completion"]["result"] for r in b["jobs"] if r["kind"] == kind)
            for key in ("checksum", "initial_loss", "final_loss"):
                if left[key] is not None:
                    assert abs(left[key] - right[key]) < 1e-6
    print("All corresponding numerical results agreed", flush=True)


if __name__ == "__main__":
    main()
