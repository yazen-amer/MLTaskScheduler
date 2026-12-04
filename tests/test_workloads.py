import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor

import pytest

pytest.importorskip("torch", reason="CPU ML tests require Python 3.12/3.13 and the worker extra")

from mlscheduler.workloads import execute  # noqa: E402


def payload(kind, **parameters):
    return {
        "kind": kind,
        "parameters": parameters,
        "cpu": 1,
        "memory_mb": 512,
        "gpu": 0,
        "priority": 0,
    }


def test_real_inference_is_seeded_and_runs_in_spawned_child():
    with ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        first = pool.submit(execute, payload("inference", seed=7)).result(timeout=60)
        second = pool.submit(execute, payload("inference", seed=7)).result(timeout=60)
    assert first["pid"] != os.getpid()
    assert first["checksum"] == second["checksum"]
    assert first["device"] == "cpu"
    assert first["execution_finished_unix"] >= first["execution_started_unix"]


def test_training_performs_gradient_updates_and_reduces_loss():
    result = execute(payload("training", epochs=20, samples=256, seed=3))
    assert result["final_loss"] < result["initial_loss"]
    assert result["duration_seconds"] > 0


def test_workload_revalidates_inputs():
    with pytest.raises(ValueError):
        execute(payload("training", epochs=101))
    with pytest.raises(ValueError, match="CPU"):
        execute({**payload("inference"), "gpu": 1})
