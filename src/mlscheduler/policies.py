"""Deterministic placement policies, independent of HTTP and database transactions."""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Strategy(StrEnum):
    FIFO = "fifo"
    ROUND_ROBIN = "round_robin"
    RESOURCE_AWARE = "resource_aware"


@dataclass(frozen=True)
class Request:
    cpu: int
    memory_mb: int
    gpu: int = 0


@dataclass(frozen=True)
class Capacity:
    id: UUID
    cpu: int
    memory_mb: int
    max_jobs: int
    reserved_cpu: int = 0
    reserved_memory_mb: int = 0
    reserved_jobs: int = 0
    accepting: bool = True

    @classmethod
    def from_worker(cls, worker):
        return cls(**{field: getattr(worker, field) for field in cls.__dataclass_fields__})

    def fits(self, request: Request) -> bool:
        return (
            self.accepting
            and request.gpu == 0
            and self.reserved_cpu + request.cpu <= self.cpu
            and self.reserved_memory_mb + request.memory_mb <= self.memory_mb
            and self.reserved_jobs < self.max_jobs
        )


def choose_worker(
    request: Request, workers: Sequence[Capacity], strategy: Strategy, cursor: UUID | None = None
) -> Capacity | None:
    """Workers must be in ascending UUID order; callers retain that order across placements."""
    if strategy == Strategy.ROUND_ROBIN:
        start = bisect_right([w.id for w in workers], cursor) if cursor is not None else 0
        for offset in range(len(workers)):
            worker = workers[(start + offset) % len(workers)]
            if worker.fits(request):
                return worker
        return None
    feasible = (worker for worker in workers if worker.fits(request))
    if strategy == Strategy.FIFO:
        return next(feasible, None)
    if strategy != Strategy.RESOURCE_AWARE:
        raise ValueError(f"Unknown strategy: {strategy}")

    def residual(worker: Capacity):
        # Best-fit packing: preserve larger empty workers for requests that need them.
        return (
            (worker.cpu - worker.reserved_cpu - request.cpu) / worker.cpu
            + (worker.memory_mb - worker.reserved_memory_mb - request.memory_mb) / worker.memory_mb,
            worker.id,
        )

    return min(feasible, key=residual, default=None)
