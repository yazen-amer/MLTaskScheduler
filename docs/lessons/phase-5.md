# Phase 5: measuring the scheduler

Use this in two or three sittings, at your own pace. Keep [the answers](phase-5-answers.md)
closed until you have tried the questions. Start with [the experiment report](../verification/phase-5.md).
The goal is to defend a measurement and its limits, rather than memorize a speedup.

## What actually changed

The scheduler already ran real jobs and recovered ownership after failures. This phase adds
repeatable experiments and two changes motivated by measurements: batching recovery reads,
and an optional Linux CPU forkserver startup path. The portable default remains `spawn`.

Read `benchmarks/control.py`, `reference_recovery.py`, `startup.py`, `cluster.py`, and
`workloads.json`, followed by `recovery.py`, `execution.py`, and `worker.py` in `src/mlscheduler`.
The benchmark Compose project has its own database and port. Its cleanup must never target
the development project. A benchmark that destroys unrelated state is a broken benchmark.

## Follow one job through the clocks

```mermaid
flowchart LR
    A[Planned arrival] --> B[API creation]
    B -->|queue wait| C[Assignment and reservation]
    C --> D[Worker claim]
    D -->|startup| E[Workload begins]
    E -->|compute| F[Workload ends]
    F -->|publication| G[Fenced terminal result]
```

The driver submits a seeded payload at a planned offset. The API records creation. A dispatch
transaction recovers expired ownership, chooses placement, reserves resources and commits.
The worker claims its attempt and starts a dedicated child. The child imports/initializes,
executes PyTorch and writes its result. The parent publishes it through the fenced API.

Creation to first assignment is queue wait. Creation to terminal state is job latency. Child
reported workload duration excludes framework/process startup and publication. Claim to
workload start exposes that missing cost. Server dispatch timing excludes network transport
and response encoding; HTTP timing includes more. Never subtract clocks from unrelated hosts
without knowing their synchronization. These local containers share the host wall clock.

Throughput here is successful jobs divided by a finite batch's makespan. It is not sustainable
arrival capacity. A closed finite workload cannot establish an overload SLO. Percentiles of six
jobs describe those six jobs; they are weak estimates of a future latency distribution.

## Recovery reads and locks

The old recovery path queried active work separately for every historical worker. That is an
N+1 query pattern: increasing the worker table increases round trips even when nobody is busy.
The new path locks workers in the same order, reads active jobs in one query, reads current
attempts together, then applies the existing ownership rules grouped by worker.

Fewer SQL calls do not remove centralized locking. All historical workers are still scanned
and locked. The benchmark uses idle fixtures, including retired workers, to isolate this cost.
It does not prove active-cluster throughput improves by the same factor. Filtering retired
workers would be tempting, but inconsistent active ownership on a retired worker must still
be reconciled. The regression test preserves that behavior.

Alternative: one query per worker is simpler but costly at scale. Alternative: partition recovery
or use narrower locks; that changes concurrency reasoning and needs a separate design. Batching
reduces round trips without changing the ownership contract. Database memory and lock contention
remain scaling limits.

## Dedicated children and startup

`spawn` imports Python and PyTorch in a fresh process for every attempt. Short computations can
therefore spend most of their lifetime starting. An optional forkserver preloads imports once
before the worker registers, then creates a fresh child per attempt. It is not a pool of reusable
execution slots. Killing one child must leave another child alive, which the test checks.

Broker preparation is a real startup cost and consumes memory. Report it separately, not as
free work. The broker performs no model operations. Import side effects can still create threads;
this measured CPU setup is not a promise that arbitrary libraries, GPU contexts or platforms are
safe to fork. Keep `spawn` as the default. If the broker fails, startup can fail or stall and leases
can expire. A parent must still stop children after losing ownership, and result publication stays fenced.

Alternative: persistent process pools amortize initialization but complicate per-attempt kill,
state contamination and cancellation. Threads share memory and cannot independently stop an
arbitrary Python/PyTorch computation safely. Those are different designs, not free optimizations.

## Comparing policies fairly

All policies receive the same manifests, declared capacities, CPU/memory limits and startup backend.
Each normal trial warms up outside its measured segment. Normal trials reuse warm workers, reset the
round-robin cursor and require zero reservations; history remains. Policy order rotates, but these
are repeated warm observations, not independent cold-machine replicas. The laptop and Docker VM
remain shared resources. Fault trials start a fresh cluster and kill a worker after claimed ownership;
`running` does not prove that model computation has begun.

Reserved CPU divided by declared capacity measures admission occupancy. It is not hardware CPU
utilization: a reserved child may still be importing or waiting. Raw Docker CPU/memory samples are
separate, coarse observations. A memory cap is also different from a job's declared memory request.
Policy rankings on six-job batches should not become universal recommendations.

## Interview questions

1. What is the difference between throughput and latency?
2. Why does a tiny model duration not imply a fast job?
3. What does the control experiment isolate, and what does it exclude?
4. How does the query count change with historical worker count?
5. Why retain locks and reconciliation of retired workers?
6. Why keep broker preparation outside the measured job segment but still report it?
7. Why are reservation occupancy and actual CPU utilization different?
8. What biases remain after rotating policy order?
9. Why is kill-to-success larger than the retry backoff?
10. What evidence would justify claiming a general throughput improvement?

Scenarios: (a) Recovery queries fall sharply but job throughput barely changes. Explain two plausible
causes and the next measurement. (b) A policy has a better median throughput and a worse worst trial.
What should the report say, and what would you measure before deploying it?

Exercise: calculate each policy's median and range from all trials. Then recompute queue wait after
removing the slowest job. Explain why presenting only that second number would mislead a reviewer.
Debugging exercise: a benchmark reports high reserved CPU but low Docker CPU. Trace startup,
database waits, parent polling and publication before changing the placement algorithm.

You are ready when you can draw every clock boundary, explain the query-count regression test,
defend the backend choice and list limitations without reading the report. Teach back: **why does
130 SQL calls becoming three not establish a 43x faster distributed scheduler?** Stop before Phase 6.
