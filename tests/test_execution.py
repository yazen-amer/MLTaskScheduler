import multiprocessing
from time import sleep

from mlscheduler.execution import JobProcess


def stalled_child(payload, result_path):
    # Deliberate fault injection; this is not an ML benchmark workload.
    sleep(60)


def test_running_child_can_be_independently_cancelled():
    task = JobProcess({"assignment_token": "test-token"}, target=stalled_child)
    pid = task.process.pid
    try:
        assert task.process.is_alive()
        task.cancel()
        assert not task.process.is_alive()
        assert task.completion["outcome"] == "cancelled"
    finally:
        task.close()
    assert pid not in {p.pid for p in multiprocessing.active_children()}


def test_worker_stops_its_child_when_heartbeat_ownership_is_rejected(monkeypatch):
    from urllib.error import HTTPError

    from mlscheduler import worker
    from mlscheduler.config import Settings

    tasks = []

    class FakeClient:
        heartbeats = 0

        def __init__(self, *_):
            pass

        def post(self, path, body=None):
            if path.endswith("/heartbeat"):
                self.heartbeats += 1
                if self.heartbeats > 1:
                    raise HTTPError(path, 409, "expired", {}, None)
                return {"safe_control_seconds": 3, "owned_tokens": [], "cancel_tokens": []}
            if path.endswith("/claim"):
                return [{"assignment_token": "token", "id": "job", "status": "running"}]
            return {}

    def launch(job):
        task = JobProcess(job, target=stalled_child)
        tasks.append(task)
        return task

    monkeypatch.setattr(worker, "ClusterClient", FakeClient)
    monkeypatch.setattr(
        worker, "Settings", lambda: Settings(heartbeat_interval_seconds=0.1, poll_interval=0.05)
    )
    monkeypatch.setattr(worker, "JobProcess", launch)
    monkeypatch.setattr(worker, "observed_rss_mb", lambda: 0)
    monkeypatch.setattr(worker, "discover_cpu", lambda: 2)
    monkeypatch.setattr(worker, "discover_memory_mb", lambda: 1024)
    monkeypatch.setattr(worker.signal, "signal", lambda *_: None)
    worker.main()
    assert len(tasks) == 1 and tasks[0].process._closed
