"""Isolated real-worker policy and recovery trials. Never resets the development database."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread
from time import monotonic, perf_counter, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
FILE = Path(__file__).with_name("compose.yaml")
TOKEN = "benchmark-local-cluster-token"
BASE = "http://127.0.0.1:18000"
TERMINAL = {"succeeded", "failed", "cancelled"}
CLUSTER_ENV = None


def compose(*args, env=None):
    result = subprocess.run(
        ["docker", "compose", "-f", str(FILE), "-p", "mlsbench", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout


def guard():
    ids = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=mlsbench"], text=True
    ).split()
    for cid in ids:
        labels = json.loads(subprocess.check_output(["docker", "inspect", cid], text=True))[0][
            "Config"
        ]["Labels"]
        files = labels.get("com.docker.compose.project.config_files", "").replace("\\", "/").lower()
        if str(FILE).replace("\\", "/").lower() not in files:
            raise RuntimeError("Refusing to operate on unrelated mlsbench containers")


def request(path, body=None):
    req = Request(
        BASE + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Cluster-Token": TOKEN},
    )
    with urlopen(req, timeout=15) as response:
        return json.load(response)


def timestamp(value):
    return datetime.fromisoformat(value).timestamp()


def stats(values):
    values = sorted(values)
    if not values:
        return None

    def p(q):
        x = (len(values) - 1) * q
        a = int(x)
        b = min(a + 1, len(values) - 1)
        return values[a] + (values[b] - values[a]) * (x - a)

    return {"n": len(values), "p50": p(0.5), "p95": p(0.95), "min": values[0], "max": values[-1]}


class Resources:
    def __init__(self, ids):
        self.ids = ids
        self.stop = Event()
        self.samples = []
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            begin = monotonic()
            try:
                run = subprocess.run(
                    ["docker", "stats", "--no-stream", "--format", "{{json .}}", *self.ids],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.samples.append(
                    {
                        "begin_monotonic": begin,
                        "end_monotonic": monotonic(),
                        "rows": [json.loads(x) for x in run.stdout.splitlines() if x.strip()],
                        "error": run.stderr if run.returncode else None,
                    }
                )
            except Exception as error:
                self.samples.append({"begin_monotonic": begin, "error": str(error)})
            self.stop.wait(1)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=12)


def drive(payloads, timeout=240, fault=None, policy="fifo"):
    begin = monotonic()
    jobs = []
    submissions = []
    dispatches = []
    occupancy = []
    next_sample = 0
    fault_event = None
    while True:
        elapsed = monotonic() - begin
        for entry in payloads[len(jobs) :]:
            if entry.get("at", 0) > elapsed:
                break
            body = {k: v for k, v in entry.items() if k != "at"}
            sent = monotonic()
            job = request("/v1/jobs", body)
            submissions.append(
                {"planned_offset": entry.get("at", 0), "sent_offset": sent - begin, "id": job["id"]}
            )
            jobs.append(job)
        start = perf_counter()
        result = request("/internal/dispatch?strategy=" + policy, {})
        dispatches.append(
            {
                "since_start": monotonic() - begin,
                "http_ms": (perf_counter() - start) * 1000,
                **result,
            }
        )
        if elapsed >= next_sample:
            jobs = [request("/v1/jobs/" + j["id"]) for j in jobs]
            workers = request("/v1/workers")
            occupancy.append({"offset": monotonic() - begin, "workers": workers})
            next_sample = elapsed + 0.25
            if fault and fault_event is None:
                candidates = [
                    j
                    for j in jobs
                    if j["status"] == "running" and j["worker_id"] == fault["worker_id"]
                ]
                if candidates:
                    # Running denotes claimed ownership, and may still include framework startup.
                    cid = compose("ps", "-q", "big", env=fault["env"]).strip()
                    guard()
                    subprocess.run(
                        ["docker", "kill", cid], check=True, capture_output=True, timeout=15
                    )
                    fault_event = {
                        "job_id": candidates[0]["id"],
                        "kill_offset": monotonic() - begin,
                        "worker_id": fault["worker_id"],
                        "kind": "forced worker termination during claimed attempt",
                    }
            if len(jobs) == len(payloads) and all(j["status"] in TERMINAL for j in jobs):
                break
        if elapsed > timeout:
            raise TimeoutError(f"Jobs did not terminate: {[(j['id'], j['status']) for j in jobs]}")
        sleep(0.1)
    attempts = {j["id"]: request("/v1/jobs/" + j["id"] + "/attempts") for j in jobs}
    queue = [
        timestamp(attempts[j["id"]][0]["assigned_at"]) - timestamp(j["created_at"])
        for j in jobs
        if attempts[j["id"]]
    ]
    latency = [timestamp(j["finished_at"]) - timestamp(j["created_at"]) for j in jobs]
    makespan = max(timestamp(j["finished_at"]) for j in jobs) - min(
        timestamp(j["created_at"]) for j in jobs
    )
    startup = [
        j["result"]["execution_started_unix"] - timestamp(j["started_at"])
        for j in jobs
        if j["result"]
    ]
    publication = [
        timestamp(j["finished_at"]) - j["result"]["execution_finished_unix"]
        for j in jobs
        if j["result"]
    ]
    final = request("/v1/workers")
    assert all(
        w["reserved_cpu"] == w["reserved_memory_mb"] == w["reserved_jobs"] == 0 for w in final
    )
    recovery = None
    if fault_event:
        victim = next(j for j in jobs if j["id"] == fault_event["job_id"])
        history = attempts[victim["id"]]
        assert victim["status"] == "succeeded" and len(history) == 2
        assert (
            history[0]["status"] == "expired"
            and history[1]["worker_id"] != fault_event["worker_id"]
        )
        # Shared host wall clock across containers. Completion is observed by the driver.
        recovery = {
            **fault_event,
            "completion_observed_seconds_after_kill": monotonic()
            - begin
            - fault_event["kill_offset"],
            "attempt_history": history,
        }
    weighted_cpu = sum(
        (b["offset"] - a["offset"]) * sum(w["reserved_cpu"] for w in a["workers"]) / 3
        for a, b in zip(occupancy, occupancy[1:], strict=False)
    )
    measured = occupancy[-1]["offset"] - occupancy[0]["offset"] if len(occupancy) > 1 else 0
    return {
        "jobs": jobs,
        "attempts": attempts,
        "submissions": submissions,
        "dispatch_samples": dispatches,
        "occupancy_samples": occupancy,
        "final_workers": final,
        "recovery": recovery,
        "metrics": {
            "finite_batch_makespan_seconds": makespan,
            "successful_jobs_per_second": sum(j["status"] == "succeeded" for j in jobs) / makespan,
            "completion_counts": dict(Counter(j["status"] for j in jobs)),
            "first_assignment_queue_seconds": stats(queue),
            "terminal_latency_seconds": stats(latency),
            "claim_to_workload_start_seconds": stats(startup),
            "compute_end_to_publication_seconds": stats(publication),
            "dispatch_server_ms": stats([r["elapsed_ms"] for r in dispatches]),
            "dispatch_http_ms": stats([r["http_ms"] for r in dispatches]),
            "sampled_reserved_cpu_fraction_of_initial_capacity": weighted_cpu / measured
            if measured
            else None,
        },
    }


def trial(policy, scenario, payloads, number, is_fault=False):
    global CLUSTER_ENV
    fresh = CLUSTER_ENV is None or is_fault
    if fresh:
        env = os.environ.copy()
        env.update(
            MLS_BENCH_STRATEGY="fifo",
            MLS_BENCH_START_METHOD="forkserver",
            MLS_BENCH_BIG_ID="10000000" + str(uuid4())[8:],
            MLS_BENCH_SMALL_ID="20000000" + str(uuid4())[8:],
        )
        CLUSTER_ENV = env
    env = CLUSTER_ENV
    big, small = env["MLS_BENCH_BIG_ID"], env["MLS_BENCH_SMALL_ID"]
    row = {
        "policy": policy,
        "scenario": scenario,
        "trial": number,
        "worker_ids": {"big": big, "small": small},
        "cluster_reused": not fresh,
        "execution_start_method": "forkserver",
    }
    resources = None
    try:
        begin = monotonic()
        if fresh:
            guard()
            compose("down", "--timeout", "90", env=env)
            compose("up", "-d", "--wait", "api", "big", "small", env=env)
            deadline = monotonic() + 150
            while {w["id"] for w in request("/v1/workers")} != {big, small}:
                if monotonic() > deadline:
                    raise TimeoutError("workers did not register")
                sleep(0.1)
        row["cluster_readiness_seconds"] = monotonic() - begin
        # Reset only the cursor in our isolated lab, after all preceding jobs terminated.
        guard()
        compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "scheduler",
            "-d",
            "scheduler",
            "-c",
            "UPDATE scheduler_state SET last_worker_id=NULL WHERE id=1",
            env=env,
        )
        warm = [
            {
                "kind": "inference",
                "parameters": {"iterations": 10, "seed": 7},
                "resources": {"cpu": 2, "memory_mb": 256},
            },
            {
                "kind": "inference",
                "parameters": {"iterations": 10, "seed": 8},
                "resources": {"cpu": 1, "memory_mb": 256},
            },
        ]
        row["warmup"] = drive(warm, policy=policy)
        resources = Resources(compose("ps", "-q", env=env).split())
        row["run"] = drive(
            payloads, fault={"worker_id": big, "env": env} if is_fault else None, policy=policy
        )
        row["status"] = "complete"
    except Exception as error:
        row["status"] = "error"
        row["error"] = repr(error)
    finally:
        if resources:
            resources.close()
            row["resource_samples"] = resources.samples
        row["diagnostic_log_tail"] = compose("logs", "--no-color", "--tail", "30", env=env)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--fault-trials", type=int, default=3)
    parser.add_argument(
        "--policies",
        nargs="+",
        choices=["fifo", "round_robin", "resource_aware"],
        default=["fifo", "round_robin", "resource_aware"],
    )
    parser.add_argument(
        "--scenarios", nargs="+", choices=["homogeneous", "mixed"], default=["homogeneous", "mixed"]
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output path; prior trials are never overwritten")
    if args.trials < 1 or args.fault_trials < 0:
        parser.error("invalid trial counts")
    manifest = Path(__file__).with_name("workloads.json")
    workloads = json.loads(manifest.read_text())
    evidence = {
        "scope": (
            "isolated PostgreSQL/API and independent real CPU workers; "
            "host driver calls dispatch API"
        ),
        "captured_utc": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "git_revision": subprocess.check_output(
            ["git", "-c", f"safe.directory={str(ROOT).replace(chr(92), '/')}", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
        ).strip(),
        "source_sha256": {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / "src").rglob("*.py"))
        },
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "workload_manifest": workloads,
        "config": {
            "worker_timeout_seconds": 30,
            "job_lease_seconds": 30,
            "dispatch_sleep_seconds": 0.1,
            "sample_interval_seconds": 0.25,
            "initial_cpu_capacity": 3,
            "trial_reset": (
                "warm workers reused; jobs terminal and reservations zero; "
                "RR cursor reset between trials"
            ),
            "capacities": {"big": [2, 1024, 2], "small": [1, 512, 1]},
            "limitations": (
                "finite batches, shared laptop/VM; reservation utilization "
                "is not physical CPU utilization"
            ),
        },
        "trials": [],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def save(row):
        evidence["trials"].append(row)
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {k: row[k] for k in ("policy", "scenario", "trial", "status")}, ensure_ascii=True
            ),
            flush=True,
        )
        if row["status"] != "complete":
            raise SystemExit("Trial failed; all completed records and error retained")

    try:
        for number in range(args.trials):
            policies = (
                args.policies[number % len(args.policies) :]
                + args.policies[: number % len(args.policies)]
            )
            for scenario in args.scenarios[:: 1 if number % 2 == 0 else -1]:
                for policy in policies:
                    save(trial(policy, scenario, workloads["scenarios"][scenario], number))
        for number in range(args.fault_trials):
            payload = [
                {
                    "kind": "training",
                    "parameters": {"samples": 8192, "epochs": 100, "seed": 100 + number},
                    "resources": {"cpu": 1, "memory_mb": 256},
                    "max_attempts": 3,
                }
            ]
            save(trial("fifo", "worker_kill", payload, number, True))
    finally:
        if CLUSTER_ENV is not None:
            guard()
            compose("down", "--timeout", "90", env=CLUSTER_ENV)


if __name__ == "__main__":
    main()
