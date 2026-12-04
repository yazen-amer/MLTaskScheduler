"""Verify real, overlapping CPU ML execution across at least two independent workers."""

import argparse
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path(".test-tmp-e2e/evidence.json"))
    args = parser.parse_args()

    def request(path, body=None):
        req = Request(
            args.base_url + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    deadline = monotonic() + 90
    while True:
        workers = request("/v1/workers")
        if sum(w["accepting"] for w in workers) >= 2:
            break
        if monotonic() > deadline:
            raise RuntimeError("Start at least two workers with the execution Compose profile")
        sleep(0.25)
    submitted = []
    for i in range(8):
        kind = "training" if i % 2 == 0 else "inference"
        parameters = (
            {"samples": 8192, "epochs": 100, "seed": i}
            if kind == "training"
            else {"batch_size": 1024, "iterations": 1000, "seed": i}
        )
        submitted.append(request("/v1/jobs", {"kind": kind, "parameters": parameters}))
    peak_running = 0
    deadline = monotonic() + 180
    while True:
        jobs = [request(f"/v1/jobs/{j['id']}") for j in submitted]
        peak_running = max(peak_running, sum(j["status"] == "running" for j in jobs))
        if all(j["status"] in ("succeeded", "failed") for j in jobs):
            break
        if monotonic() > deadline:
            raise TimeoutError(f"Jobs did not complete: {[(j['id'], j['status']) for j in jobs]}")
        sleep(0.1)
    workers = request("/v1/workers")
    successful = [j for j in jobs if j["status"] == "succeeded"]
    overlapping = []
    for i, left in enumerate(successful):
        for right in successful[i + 1 :]:
            a, b = left["result"], right["result"]
            if max(a["execution_started_unix"], b["execution_started_unix"]) < min(
                a["execution_finished_unix"], b["execution_finished_unix"]
            ):
                overlapping.append(
                    {
                        "left": left["id"],
                        "right": right["id"],
                        "different_workers": left["worker_id"] != right["worker_id"],
                        "different_processes": (a["hostname"], a["pid"])
                        != (b["hostname"], b["pid"]),
                    }
                )
    evidence = {
        "description": "Phase 2 functional evidence; not a performance benchmark",
        "jobs": jobs,
        "workers": workers,
        "peak_sampled_running_jobs": peak_running,
        "overlapping_execution_pairs": overlapping,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    assert len(successful) == 8, f"Some ML jobs failed; inspect {args.output}"
    assert len({j["worker_id"] for j in jobs}) >= 2, "Jobs did not use two workers"
    assert any(p["different_workers"] for p in overlapping), "No cross-worker computation overlap"
    assert any(not p["different_workers"] and p["different_processes"] for p in overlapping), (
        "No within-worker child-process computation overlap"
    )
    assert all(
        j["result"]["final_loss"] < j["result"]["initial_loss"]
        for j in jobs
        if j["kind"] == "training"
    )
    used = {j["worker_id"] for j in jobs}
    assert all(
        (w["reserved_jobs"], w["reserved_cpu"], w["reserved_memory_mb"]) == (0, 0, 0)
        for w in workers
        if w["id"] in used
    ), "Capacity was not released"
    print(
        f"PASS: 8 real ML jobs, {len(used)} workers, overlapping computation across and within "
        f"workers; reservations released. Evidence: {args.output}"
    )


if __name__ == "__main__":
    main()
