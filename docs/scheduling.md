# Phase 3 scheduling contracts

Phase 4 supersedes the previous failure/cancellation boundaries and shared-pool execution model;
see [current reliability contracts](reliability.md). Placement-policy rules remain unchanged.


The control plane implements three deterministic worker-selection policies. Select one with
`MLS_SCHEDULING_STRATEGY=fifo|round_robin|resource_aware` on the **API**, then recreate the API
container. `GET /v1/scheduling` reports the active policy and common queue contract. The scheduler
process still requests dispatch ticks; it does not maintain independent placement state.

## Shared rules: compare one variable at a time

All three policies use the same admission checks, priority ordering, batch size and backfilling.
Requests must fit remaining CPU slots, declared memory and concurrent-job slots. Draining workers
are excluded. GPU requests remain queued because there are no GPU workers.

Feasible jobs are ordered by **priority descending, creation time ascending, UUID ascending**.
FIFO means first-fit worker selection with FIFO ordering *within a priority class*. Equal-priority
workloads produce a global FIFO baseline. It is not a strict global FIFO policy under mixed priorities.
Higher-priority arrivals do not preempt already assigned work. All comparisons must disclose priorities.

Before applying the 64-row batch limit, SQL filters requests that fit at least one worker's current
free capacity. Thus 70 impossible high-priority jobs cannot hide the first feasible job. Dispatch
rechecks capacity after every placement because earlier decisions consume the query's initial budget.
An unplaceable job is left queued; it is not failed or silently assigned. A later tick reexamines it.

Backfilling lets smaller work pass a job that currently cannot fit. This improves access to free
capacity but can starve a large feasible job if small jobs keep arriving. Strict priority can also
starve low-priority work under sustained high-priority arrivals. Aging, preemption and reservations
for future capacity are not implemented. Phase 3 fixes the bounded infeasible-window bug, not every
possible fairness problem.

## Worker-selection policies

Workers are in ascending UUID order, independently of hostnames or registration response timing.
`Capacity` is an immutable snapshot; `Request` contains CPU/MiB/GPU requirements. The pure
`choose_worker` function proposes a node. `cluster.dispatch` owns locks, reservations and commits.

| Policy | Selection rule | Benefits | Costs and appropriate use |
|---|---|---|---|
| `fifo` | First feasible node in UUID order | Simple, deterministic reference | Packs early nodes incidentally and may consume a large node with small work; useful baseline |
| `round_robin` | Start after the last selected UUID, wrap, skip nodes that do not fit | Rotates placement across eligible nodes | Counts turns, not work or duration; useful for similar jobs/nodes, not a utilization guarantee |
| `resource_aware` | Feasible node with lowest normalized residual CPU + memory after placement | Best-fit packing can preserve large nodes for large jobs | More scoring work; may concentrate jobs and cause fragmentation elsewhere; useful for heterogeneous capacities |

Resource-aware score:

```text
(capacity_cpu - reserved_cpu - request_cpu) / capacity_cpu
+ (capacity_memory - reserved_memory - request_memory) / capacity_memory
```

Lower is tighter packing; UUID breaks ties. The score includes current *reservations*, not observed
RSS or measured CPU utilization. Equal weights are a deliberate simple heuristic, not an optimal
packing proof. Job-slot count is a feasibility constraint rather than a score term. Runtime estimates
and GPU simulation are absent.

Concrete example: node A has 4 CPU/2048 MiB; B has 1 CPU/512 MiB. A small job (1 CPU/512 MiB)
arrives before a large job (4 CPU/2048 MiB). First-fit on A blocks the large job until the small one
finishes. Best-fit selects B for the small job, leaving A available. This is a tested placement
advantage for that input, not evidence of a general throughput improvement.

## Persistent round-robin state

Migration 0003 adds a singleton `scheduler_state` row containing the last selected worker UUID.
Round-robin locks that row **before** worker rows and updates its cursor in the same transaction
as the assignments. Concurrent dispatch cannot advance an independent in-memory cursor. New API
processes read the committed cursor. If the old node disappears or drains, `bisect_right` finds
the next UUID in the current worker list, wrapping when necessary. Empty clusters return no placement.

Other policies do not use or update this cursor. Switching away and back resumes the prior round-robin
position. It is configuration, not randomness. Direct service calls default to FIFO for compatibility.

## Transaction order and limits

```mermaid
flowchart LR
    Config[API policy setting] --> Dispatch[Dispatch tick]
    Dispatch --> Cursor[RR only: lock cursor]
    Cursor --> Workers[Lock accepting workers in UUID order]
    Workers --> Queue[SQL feasibility, priority order, LIMIT 64]
    Queue --> Policy[Pure worker selection]
    Policy --> Reserve[Recheck, reserve, assign token]
    Reserve --> Commit[Commit assignment and RR cursor together]
```

Existing claim, completion and drain transactions continue to lock worker then job. None locks the
cursor after a worker. This avoids introducing a reverse lock order. Worker-row locks still serialize
placement and protect capacity; adding a pure policy does not relax the transaction invariant.

For B candidate jobs and W accepting workers, pure FIFO and round-robin are O(W) worst case per
decision; best-fit is O(W). FIFO can exit early; best-fit scores every feasible node. Round-robin
currently constructs an O(W) UUID list and performs binary search plus a bounded scan. Snapshot
conversion in dispatch also costs O(W) per candidate. A batch has O(BW) application work and O(W)
snapshot memory, with B<=64. PostgreSQL adds scan/filter/sort/lock costs that depend on queue size
and plans; the OR feasibility predicate grows with W. The priority index does not imply every query
can avoid a sort. The code retains centralized worker locks and one HTTP request per dispatch tick.
EXPLAIN and large-cluster redesign belong to evidence-driven optimization, not complexity claims.

## Verification and initial baselines

`tests/test_policies.py` checks resource exhaustion, drained nodes, heterogeneous placement, priority,
more-than-64 impossible jobs, cursor persistence across sessions, concurrent submissions/dispatch
for every strategy, and active API configuration. The complete suite includes real PostgreSQL and
PyTorch regressions. `scripts/e2e.py` also runs against two independent worker containers per policy.

`benchmarks/placement.py` measures the pure selection function with fixed seeded request/worker
snapshots at 4, 16 and 64 nodes. It warms up, rotates policy order and retains five trials per
configuration. It records host/Python metadata and median/p95 per-call times. It does not update
resource reservations, execute jobs, measure database dispatch latency, or simulate completion.
Results are an initial CPU decision baseline only. Full throughput/queue-latency/utilization and
recovery benchmarks remain Phase 5.

```powershell
uv run python benchmarks/placement.py
$env:MLS_SCHEDULING_STRATEGY = 'round_robin'
docker compose up -d --no-deps --force-recreate --wait api
Invoke-RestMethod http://127.0.0.1:8000/v1/scheduling
python scripts/e2e.py
```

Run policy changes between workloads, not while collecting comparative results. An API restart is
not a scheduler state reset. Retain the same worker resource budgets and priorities between runs.
