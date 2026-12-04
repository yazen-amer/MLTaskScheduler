"""Independent worker parent coordinating bounded spawned execution processes."""

import logging
import multiprocessing
import os
import signal
import socket
from concurrent.futures import Future, ProcessPoolExecutor
from threading import Event
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from uuid import uuid4

from mlscheduler.client import ClusterClient
from mlscheduler.config import Settings
from mlscheduler.workloads import execute


def observed_rss_mb() -> int:
    import psutil

    parent = psutil.Process()
    total = 0
    for process in [parent, *parent.children(recursive=True)]:
        try:
            total += process.memory_info().rss
        except psutil.NoSuchProcess:
            pass
    return total // (1024 * 1024)


def discover_cpu() -> int:
    """Respect Linux affinity and cgroup v2 CPU quotas, then bound by declared slots."""
    count = (
        len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    )
    try:
        from pathlib import Path

        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            count = min(count, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return count


def discover_memory_mb() -> int:
    from pathlib import Path

    import psutil

    capacity = psutil.virtual_memory().total
    try:
        limit = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if limit != "max":
            capacity = min(capacity, int(limit))
    except (OSError, ValueError):
        pass
    # Reserve a quarter for interpreter/framework overhead; this is not per-job isolation.
    return max(64, capacity * 3 // 4 // (1024 * 1024))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings()
    client = ClusterClient(settings.api_url, settings.cluster_token)
    worker_id = str(uuid4())  # Fresh identity on every parent-process restart.
    root = f"/internal/workers/{worker_id}"
    stopping = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    registration = {
        "id": worker_id,
        "name": socket.gethostname(),
        "cpu": min(settings.worker_cpu, discover_cpu()),
        "memory_mb": min(settings.worker_memory_mb, discover_memory_mb()),
        "max_jobs": settings.worker_concurrency,
    }
    while True:
        try:
            client.post("/internal/workers", registration)
            break
        except (URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, HTTPError) and exc.code < 500:
                raise
            logging.warning("Registration failed: %s", exc)
            if stopping.wait(1):
                return
    logging.info("registered worker=%s capacity=%s", worker_id, registration)
    # Jobs and pending completion bodies remain here until the API acknowledges them.
    active: dict[str, tuple[dict, Future, dict | None]] = {}
    drained = False
    last_report = 0.0
    with ProcessPoolExecutor(
        max_workers=settings.worker_concurrency, mp_context=multiprocessing.get_context("spawn")
    ) as executor:
        while True:
            try:
                if stopping.is_set() and not drained:
                    client.post(root + "/drain")
                    drained = True
                for job_id, (job, future, completion) in list(active.items()):
                    if not future.done():
                        continue
                    if completion is None:
                        try:
                            completion = {
                                "assignment_token": job["assignment_token"],
                                "outcome": "succeeded",
                                "result": future.result(),
                            }
                        except Exception as exc:
                            completion = {
                                "assignment_token": job["assignment_token"],
                                "outcome": "failed",
                                "error": f"{type(exc).__name__}: {exc}"[:2048],
                            }
                        active[job_id] = (job, future, completion)
                    client.post(root + f"/jobs/{job_id}/complete", completion)
                    logging.info(
                        "worker=%s job=%s outcome=%s", worker_id, job_id, completion["outcome"]
                    )
                    del active[job_id]
                assignments = client.post(root + "/claim")
                for job in assignments:
                    if job["id"] not in active:
                        future = executor.submit(execute, job)
                        active[job["id"]] = (job, future, None)
                if monotonic() - last_report >= 1:
                    client.post(root + "/resources", {"rss_mb": observed_rss_mb()})
                    last_report = monotonic()
                if drained and not active and not assignments:
                    break
            except HTTPError as exc:
                if exc.code < 500:
                    raise  # Ownership/auth/schema errors require intervention, not a tight retry.
                logging.warning("API temporarily unavailable: %s", exc)
            except (URLError, TimeoutError, OSError) as exc:
                logging.warning("Control request failed; retaining pending work: %s", exc)
            sleep(settings.poll_interval)
    logging.info("worker=%s drained", worker_id)


if __name__ == "__main__":
    main()
