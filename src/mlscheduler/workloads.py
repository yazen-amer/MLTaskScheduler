"""Bounded, real CPU PyTorch work. Imported only in spawned execution children."""

import os
import socket
from time import perf_counter, time

from pydantic import TypeAdapter

from mlscheduler.schemas import ExecutionResult, JobSubmission


def execute(payload: dict) -> dict:
    import torch
    from torch import nn

    submission = TypeAdapter(JobSubmission).validate_python(
        {
            "kind": payload["kind"],
            "parameters": payload["parameters"],
            "resources": {
                "cpu": payload["cpu"],
                "memory_mb": payload["memory_mb"],
                "gpu": payload["gpu"],
            },
            "priority": payload["priority"],
        }
    )
    if submission.resources.gpu:
        raise ValueError("Phase 2 only supports real CPU execution")
    torch.set_num_threads(submission.resources.cpu)
    torch.manual_seed(submission.parameters.seed)
    torch.use_deterministic_algorithms(True)
    start = perf_counter()
    started_unix = time()
    model = nn.Sequential(nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, 8))
    result = {"initial_loss": None, "final_loss": None, "checksum": None}
    if submission.kind == "inference":
        model.eval()
        inputs = torch.randn(submission.parameters.batch_size, 128)
        with torch.inference_mode():
            for _ in range(submission.parameters.iterations):
                output = model(inputs)
        result["checksum"] = float(output.sum())
    else:
        model.train()
        inputs = torch.randn(submission.parameters.samples, 128)
        teacher = torch.randn(128, 8)
        labels = (inputs @ teacher).argmax(dim=1)
        optimizer = torch.optim.SGD(model.parameters(), lr=0.1)
        loss_fn = nn.CrossEntropyLoss()
        with torch.no_grad():
            result["initial_loss"] = float(loss_fn(model(inputs), labels))
        for _ in range(submission.parameters.epochs):
            optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(model(inputs), labels)
            loss.backward()
            optimizer.step()
        with torch.no_grad():
            result["final_loss"] = float(loss_fn(model(inputs), labels))
    return ExecutionResult(
        workload=submission.kind,
        device="cpu",
        hostname=socket.gethostname(),
        pid=os.getpid(),
        torch_version=str(torch.__version__),
        duration_seconds=perf_counter() - start,
        execution_started_unix=started_unix,
        execution_finished_unix=time(),
        **result,
    ).model_dump()
