"""One terminable child per attempt, with isolated atomic result files (no shared queue)."""

import json
import multiprocessing
import tempfile
from pathlib import Path
from time import monotonic

from mlscheduler.workloads import execute


def _probe():
    pass


def prepare_execution(start_method: str):
    """Warm a Linux CPU-only broker before registration starts ownership deadlines."""
    if start_method == "spawn":
        return
    if start_method != "forkserver" or start_method not in multiprocessing.get_all_start_methods():
        raise ValueError("forkserver is supported only on compatible POSIX CPU workers")
    multiprocessing.set_forkserver_preload(["torch", "mlscheduler.execution"])
    process = multiprocessing.get_context(start_method).Process(target=_probe)
    process.start()
    process.join(timeout=120)
    if process.is_alive():
        process.kill()
        process.join()
        raise TimeoutError("CPU forkserver did not initialize")
    code = process.exitcode
    process.close()
    if code != 0:
        raise RuntimeError(f"CPU forkserver probe failed: {code}")


def execute_to_file(payload: dict, result_path: str):
    body = {"assignment_token": payload["assignment_token"]}
    try:
        body.update(outcome="succeeded", result=execute(payload))
    except Exception as exc:
        body.update(
            outcome="failed",
            error=f"{type(exc).__name__}: {exc}"[:2048],
            retryable=isinstance(exc, (OSError, TimeoutError)),
        )
    target = Path(result_path)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(body, allow_nan=False), encoding="utf-8")
    temporary.replace(target)


class JobProcess:
    def __init__(self, job: dict, target=execute_to_file, start_method="spawn"):
        self.job = job
        self.completion: dict | None = None
        self.directory = tempfile.TemporaryDirectory(prefix="mls-attempt-")
        self.result_path = Path(self.directory.name) / "result.json"
        self.process = multiprocessing.get_context(start_method).Process(
            target=target, args=(job, str(self.result_path)), daemon=True
        )
        self.started = monotonic()
        try:
            self.process.start()
        except BaseException:
            self.directory.cleanup()
            raise

    def stop(self):
        if self.process.is_alive():
            self.process.terminate()
        self.process.join(timeout=1)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(timeout=1)
        if self.process.is_alive():
            raise RuntimeError("Execution child is still alive; cannot acknowledge cancellation")

    def cancel(self):
        self.stop()
        self.completion = {"assignment_token": self.job["assignment_token"], "outcome": "cancelled"}

    def collect(self, timeout_seconds: float):
        if self.completion is not None:
            return
        if self.process.is_alive() and monotonic() - self.started >= timeout_seconds:
            self.stop()
            self.completion = {
                "assignment_token": self.job["assignment_token"],
                "outcome": "failed",
                "error": "Execution time limit exceeded",
                "retryable": True,
            }
        elif not self.process.is_alive():
            self.process.join()
            if self.result_path.exists():
                self.completion = json.loads(self.result_path.read_text(encoding="utf-8"))
            else:
                self.completion = {
                    "assignment_token": self.job["assignment_token"],
                    "outcome": "failed",
                    "retryable": True,
                    "error": f"Child exited without a result (exit={self.process.exitcode})",
                }

    def close(self):
        self.stop()
        self.process.close()
        self.directory.cleanup()
