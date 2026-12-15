"""Pause/kill only this Compose project's workers to verify real recovery."""

import argparse
import json
import os
import subprocess
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path(".test-tmp-faults/evidence.json"))
    args = parser.parse_args()
    repository = Path(__file__).resolve().parents[1]
    token = os.environ.get("MLS_CLUSTER_TOKEN", "local-development-cluster-token")

    def request(path, body=None):
        headers = {"Content-Type": "application/json", "X-Cluster-Token": token}
        req = Request(
            args.base_url + path,
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
        )
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    def docker(*arguments):
        return subprocess.run(
            ["docker", *arguments],
            cwd=repository,
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout.strip()

    def wait(predicate, description, timeout=180):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            value = predicate()
            if value:
                return value
            sleep(0.1)
        raise TimeoutError(description)

    def live_workers():
        return [w for w in request("/v1/workers") if w["accepting"] and not w["retired"]]

    def fresh_workers():
        docker("compose", "--profile", "execution", "restart", "worker")
        wait(lambda: len(live_workers()) >= 2, "Two live worker incarnations did not register")

    def new_job():
        return request(
            "/v1/jobs",
            {
                "kind": "training",
                "parameters": {"samples": 8192, "epochs": 100, "seed": 4},
                "resources": {"cpu": 2, "memory_mb": 1024},
                "max_attempts": 3,
            },
        )

    def job(job_id):
        return request(f"/v1/jobs/{job_id}")

    def running(job_id):
        value = job(job_id)
        if value["status"] in ("succeeded", "failed"):
            raise RuntimeError("Job finished before fault injection; rerun against idle workers")
        return value if value["status"] == "running" else None

    def container_for(worker_id):
        worker = next(w for w in request("/v1/workers") if w["id"] == worker_id)
        ids = docker("compose", "--profile", "execution", "ps", "-q", "worker").splitlines()
        containers = json.loads(docker("inspect", *ids))
        owned = [c for c in containers if c["Config"]["Hostname"] == worker["name"]]
        assert (
            len(owned) == 1
            and owned[0]["Config"]["Labels"]["com.docker.compose.service"] == "worker"
        )
        assert (
            Path(owned[0]["Config"]["Labels"]["com.docker.compose.project.working_dir"]).resolve()
            == repository
        )
        return owned[0]["Id"]

    evidence = {
        "scope": "real CPU workload fault injection; not a recovery performance benchmark",
        "scenarios": [],
    }
    wait(lambda: len(live_workers()) >= 2, "Start the execution profile with two workers")
    for mode in ("pause", "kill"):
        if mode == "kill":
            fresh_workers()
        submitted = new_job()
        job_id = submitted["id"]
        active = wait(lambda selected=job_id: running(selected), "Job did not start")
        owner = active["worker_id"]
        assignment = next(
            a for a in request(f"/internal/workers/{owner}/claim", {}) if a["id"] == job_id
        )
        container = container_for(owner)
        started = monotonic()
        print(f"Injecting {mode}: job={job_id} worker={owner}", flush=True)
        paused = False
        try:
            docker(mode, container)
            paused = mode == "pause"
            assert job(job_id)["status"] in ("assigned", "running", "queued"), (
                "Fault arrived after completion; rerun against idle workers"
            )
            replacement = wait(
                lambda selected=job_id: (
                    value if (value := job(selected))["attempt_count"] >= 2 else None
                ),
                "Job was not automatically retried",
            )
            assert replacement["worker_id"] != owner
            if paused:
                docker("unpause", container)
                paused = False
            final = wait(
                lambda selected=job_id: (
                    value if (value := job(selected))["status"] in ("succeeded", "failed") else None
                ),
                "Retried workload did not finish",
            )
            assert final["status"] == "succeeded"
            history = request(f"/v1/jobs/{job_id}/attempts")
            assert [a["status"] for a in history] == ["expired", "succeeded"]
            try:
                request(
                    f"/internal/workers/{owner}/jobs/{job_id}/complete",
                    {
                        "assignment_token": assignment["assignment_token"],
                        "outcome": "failed",
                        "error": "Injected late result",
                        "retryable": True,
                    },
                )
                raise AssertionError("Stale result was accepted")
            except HTTPError as exc:
                assert exc.code == 409
            try:
                request(
                    f"/internal/workers/{owner}/heartbeat",
                    {"sequence": 1000000, "active_tokens": [], "rss_mb": 0},
                )
                raise AssertionError("Retired incarnation renewed ownership")
            except HTTPError as exc:
                assert exc.code == 409
            assert job(job_id) == final
            evidence["scenarios"].append(
                {
                    "fault": mode,
                    "job": final,
                    "attempts": history,
                    "elapsed_observed_seconds": monotonic() - started,
                    "late_completion_status": 409,
                    "retired_heartbeat_status": 409,
                }
            )
            print(f"PASS {mode}: replacement succeeded; stale result rejected", flush=True)
        finally:
            if paused:
                docker("unpause", container)

    cancelled = new_job()
    job_id = cancelled["id"]
    wait(lambda: running(job_id), "Cancellation target did not start")
    intent = request(f"/v1/jobs/{job_id}/cancel", {})
    assert intent["status"] == "cancelling"
    final = wait(
        lambda: value if (value := job(job_id))["status"] == "cancelled" else None,
        "Worker did not acknowledge running cancellation",
    )
    history = request(f"/v1/jobs/{job_id}/attempts")
    assert [a["status"] for a in history] == ["cancelled"]
    assert final["attempt_count"] == 1
    workers = request("/v1/workers")
    assert all(
        w["reserved_jobs"] == w["reserved_cpu"] == w["reserved_memory_mb"] == 0 for w in workers
    )
    evidence["scenarios"].append(
        {"fault": "running_cancellation", "job": final, "attempts": history}
    )
    evidence["workers"] = workers
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(
        f"PASS: worker faults, stale reports and running cancellation. Evidence: {args.output}",
        flush=True,
    )


if __name__ == "__main__":
    main()
