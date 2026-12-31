# Seven implementation and review gates

Implementation gates 1-7 are complete as of December 30, 2026. Phase 7's written
mock is prepared; the interactive interview and learning assessment require user
answers and remain pending. See [the audit](audit.md) and [verification](verification/phase-7.md).

Each phase ends with passing relevant checks, a correctness review, documentation, genuine commits,
a 60–90 minute lesson with separate answers, and explicit user approval before the next phase.
The original seven-day estimate is aspirational; benchmark rigor takes precedence over the calendar.

| Phase | Deliverables and exit evidence |
|---|---|
| 1: Foundation | API contracts, migrations, Compose, diagrams, decisions, persistent submit/read/list/cancel; API and database tests |
| 2: Execution | Register workers, assignment pull, separate scheduler/worker entrypoints, multiple containers, real bounded PyTorch jobs and basic concurrency; end-to-end CPU execution |
| 3: Policies | FIFO first-fit, round-robin, resource-aware placement; priorities, resource exhaustion, heterogeneous nodes and concurrent submissions; baseline measurements |
| 4: Recovery | Heartbeats, leases, attempts, fencing, bounded retries, submission idempotency, cancellation protocol; crash/restart/delayed-report fault injection |
| 5: Measurement | Seeded workload manifests, hardware capture, multiple trials, raw data, charts, latency/throughput/utilization/recovery metrics; justified optimizations with before/after evidence |
| 6: Readiness | Structured logs, Prometheus, CI including PostgreSQL, integration/end-to-end tests, configuration/security/resource review, polished reproducible setup |
| 7: Audit and interviews | Resolve critical bugs, document scaling/SPOFs, three evidence-backed resume bullets, complete interview guide and interactive mock interview |

## Original policy design (implemented and refined in Phase 3)

The exact current policies, priority semantics, complexity and limits are documented in
[scheduling.md](scheduling.md). The paragraphs below retain the initial design reasoning.

Let J be pending jobs and W workers. With a preordered queue, first-fit FIFO examines up to W
workers for the oldest job: O(W) per placement. Strict FIFO can block the queue behind an oversized
job. Round-robin examines up to W capacity-compatible workers from a rotating cursor: O(W) worst
case, promoting distribution but ignoring workload cost. A resource-aware strategy scores feasible
workers for a candidate job: O(W), or O(JW) when scanning all jobs to backfill capacity. Sorting jobs
by priority and age adds O(J log J) for a full batch; database indexes can change retrieval costs.
These are intended designs, not measured performance claims. Exact complexity will follow actual code.

Baselines must share resource feasibility rules, workload seeds, and retry settings. Keep queue
ordering separate from worker selection so placement comparisons do not silently change two variables.
Evaluate both blocking and backfilling behavior explicitly. Aging may prevent starvation under
priority load but should be added only with a clear fairness experiment.

## Benchmark discipline

Use independent workers, fixed workload manifests, warmup, repeated trials with recorded ordering,
and the same capacity budget. Capture hardware, OS, container limits, Python/PyTorch versions, BLAS
thread settings, and competing load. Report every trial and uncertainty. Separate synthetic resource
metadata from observed CPU/RSS and real device activity. Define arrival, assignment, start, finish,
and recovery timestamps before collecting data. Local containers share one physical host, so a
multi-node network or hardware scalability claim would be invalid. No speedup is promised in advance.
