"""Independent worker parent coordinating bounded spawned execution processes."""

import logging
import os
import signal
import socket
from threading import Event
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from uuid import uuid4

from mlscheduler.client import ClusterClient
from mlscheduler.config import Settings
from mlscheduler.execution import JobProcess, prepare_execution
from mlscheduler.observability import configure_logging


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
    configure_logging("worker")
    settings = Settings()
    # Broker initialization may be slow. Do it before any lease exists.
    prepare_execution(settings.execution_start_method)
    client = ClusterClient(settings.api_url, settings.cluster_token)
    worker_id = str(settings.worker_id or uuid4())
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
    while not stopping.is_set():
        try:
            client.post("/internal/workers", registration)
            break
        except (URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, HTTPError) and exc.code < 500:
                raise
            logging.warning("Registration failed: %s", exc)
            stopping.wait(1)
    if stopping.is_set():
        return
    logging.info("worker_registered", extra={"worker_id": str(worker_id)})
    active: dict[str, JobProcess] = {}
    sequence = 0
    last_ack = last_heartbeat = 0.0
    safe_control_seconds = min(settings.job_lease_seconds, settings.worker_timeout_seconds) / 2
    drained = False
    try:
        while True:
            try:
                if stopping.is_set() and not drained:
                    client.post(root + "/drain")
                    drained = True
                if monotonic() - last_heartbeat >= settings.heartbeat_interval_seconds:
                    sequence += 1
                    sent = monotonic()
                    reply = client.post(
                        root + "/heartbeat",
                        {
                            "sequence": sequence,
                            "active_tokens": list(active),
                            "rss_mb": observed_rss_mb(),
                        },
                    )
                    # Use request-start time, not response-receipt time, for conservative expiry.
                    last_ack = last_heartbeat = sent
                    safe_control_seconds = reply["safe_control_seconds"]
                    owned = set(reply["owned_tokens"])
                    for token, task in list(active.items()):
                        if token not in owned:
                            task.close()
                            del active[token]
                        elif token in reply["cancel_tokens"]:
                            task.cancel()
                for token, task in list(active.items()):
                    task.collect(settings.execution_timeout_seconds)
                    if task.completion is None:
                        continue
                    try:
                        client.post(root + f"/jobs/{task.job['id']}/complete", task.completion)
                        logging.info(
                            "job_reported",
                            extra={
                                "worker_id": str(worker_id),
                                "job_id": str(task.job["id"]),
                                "outcome": task.completion["outcome"],
                            },
                        )
                    except HTTPError as exc:
                        if exc.code != 409:
                            raise
                        # Cancellation/expiry won. Never republish a rejected result.
                        logging.info("Completion fenced: job=%s", task.job["id"])
                    task.close()
                    del active[token]
                assignments = client.post(root + "/claim")
                for job in assignments:
                    token = job["assignment_token"]
                    if job["status"] == "cancelling":
                        if token in active:
                            active[token].cancel()
                        else:
                            client.post(
                                root + f"/jobs/{job['id']}/complete",
                                {"assignment_token": token, "outcome": "cancelled"},
                            )
                    elif token not in active:
                        active[token] = (
                            JobProcess(job)
                            if settings.execution_start_method == "spawn"
                            else JobProcess(job, start_method=settings.execution_start_method)
                        )
                if drained and not active and not assignments:
                    break
            except HTTPError as exc:
                if exc.code == 409:
                    logging.warning(
                        "Worker incarnation no longer owns execution; stopping children"
                    )
                    return
                if exc.code < 500:
                    raise
                logging.warning("API temporarily unavailable: %s", exc)
            except (URLError, TimeoutError, OSError) as exc:
                logging.warning("Control request failed: %s", exc)
            if last_ack and monotonic() - last_ack >= safe_control_seconds:
                logging.warning("No timely heartbeat acknowledgement; stopping children")
                return
            sleep(settings.poll_interval)
    finally:
        for task in active.values():
            task.close()
    logging.info("worker_drained", extra={"worker_id": str(worker_id)})


if __name__ == "__main__":
    main()
