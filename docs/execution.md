# Execution contracts introduced in Phase 2

Phase 4 supersedes the previous failure/cancellation boundaries and shared-pool execution model;
see [current reliability contracts](reliability.md). Placement-policy rules remain unchanged.


Phase 3 replaces the placement/window/priority descriptions below with the current
[scheduling contract](scheduling.md). The worker claim, execution, completion and shutdown
protocols remain as described here. Phase 2 placement sections are retained as historical context.

## Running topology

The API owns database transactions. `scheduler.main` is a separate process making dispatch requests
every 250 ms by default. Each `worker.main` is another independent process/container that discovers
capacity, registers, polls assignments, and submits work to a spawned process pool. Only execution
children import torch. Workers and scheduler use HTTP rather than database credentials.

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Scheduler process
    participant A as API
    participant D as PostgreSQL
    participant W as Worker parent
    participant P as Spawned PyTorch child
    W->>A: register stable UUID for this parent lifetime
    C->>A: POST inference or training
    A->>D: queued job, version 1; commit
    S->>A: POST internal/dispatch
    A->>D: lock workers, lock queued candidates; assign + reserve; commit
    W->>A: POST claim
    A->>D: assigned -> running; commit
    A-->>W: payload + assignment token
    W->>P: execute bounded built-in workload
    W->>A: periodic process-tree RSS report
    P-->>W: checksum/loss + execution metadata
    W->>A: completion + worker/job/token
    A->>D: lock worker then job; validate owner; terminal state + release; commit
    C->>A: GET job
    A-->>C: succeeded/failed + result/error
```

The current lifecycle is `queued -> assigned -> running -> succeeded|failed`, plus
`queued -> cancelled`. `started_at` means the API accepted the worker claim, not that a child started
computing. Result `execution_started_unix` and `execution_finished_unix` bracket actual model work
after importing torch; `duration_seconds` uses a monotonic clock. They exclude queue wait, polling,
process startup and torch import. Wall-clock interval comparisons in the E2E check are valid for
these containers on one shared host; cross-machine comparisons would require clock discipline.

## Registration and capacity

`Worker` persists a UUID, hostname, advertised CPU/memory/maximum simultaneous jobs, admission flag,
reserved counters, reported process-tree RSS and timestamps. A parent creates a fresh UUID each
start; retrying registration with that same UUID and payload returns the existing registration.
Changing the payload for that UUID conflicts. Restarted processes do not inherit old assignments.

CPU discovery takes the minimum of configured slots, affinity/CPU count, and cgroup v2 CPU quota
when available. Fractional quotas round down, with one slot minimum. Memory discovery takes the
minimum of host RAM and cgroup v2 memory limit, reserves 25% for overhead, then applies the configured
capacity ceiling. The headroom is a simple safety margin, not a measured memory model. cgroup v1
limits are not auto-discovered; configure explicit ceilings there.

The default worker advertises at most 2 CPU slots, 1024 MiB and 2 concurrent jobs. Its container
has a 2 CPU quota and 2 GiB memory limit. A job requesting 1 CPU/512 MiB can therefore coexist with
one equivalent job. PyTorch intra-op threads are set to the job's CPU request. BLAS/OpenMP defaults
are constrained in the worker image. Reserved CPU is not observed utilization; RSS is a sum across
the parent and children and may count shared pages more than once. It is not per-job peak RSS.

All GPU requests remain queued because Phase 2 has no GPU workers, GPU execution or simulation.
The public schema retains optional GPU requests for later scheduling work.

## Placement transaction and ordering

`cluster.dispatch` locks worker rows in UUID order, then locks up to 64 oldest queued jobs using
`FOR UPDATE SKIP LOCKED`. It uses first-fit worker selection and backfills within that batch.
For every feasible job it adds CPU, memory and job-slot reservations and writes worker ID,
assignment token, assigned status/time. One commit publishes both assignment and reservation.

Every multi-row protocol operation follows worker-before-job ordering. Locking only jobs would
prevent two writers claiming one job but would not protect shared worker capacity. Database checks
prevent negative counters and counters above worker capacity. PostgreSQL is the deployment target;
SQLite tests verify single-thread behavior only. Concurrent dispatch and duplicate completion tests
run with independent PostgreSQL sessions.

This is deliberately a basic dispatch mechanism, not the Phase 3 policy comparison. It scans at
most B=64 jobs against W workers: O(BW) application feasibility checks, plus database lock/query costs.
It locks all worker rows for each tick, which serializes placement transactions and constrains scale.
Old infeasible jobs can fill the whole 64-job window and hide feasible work behind them. Priority
is stored, not used. Phase 3 must address explicit queue policy and add strategies fairly.

## Internal HTTP contract

Every `/internal` endpoint requires `X-Cluster-Token`. The default is a known development token;
Compose propagates an exported `MLS_CLUSTER_TOKEN` to API, scheduler and workers. Any holder can
act for any worker. This is not tenant isolation or production authentication. Public endpoints
remain unauthenticated and bind to localhost in Compose.

| Endpoint (POST) | Behavior |
|---|---|
| `/internal/workers` | Idempotent same-ID/same-payload registration |
| `/internal/dispatch` | Bounded placement batch; returns assignment count |
| `/internal/workers/{id}/claim` | Assigned -> running; returns all assigned/running work for this ID |
| `/internal/workers/{id}/resources` | Stores RSS and server receipt time; no expiry behavior |
| `/internal/workers/{id}/jobs/{job}/complete` | Validates owner/token/state and result shape; commits terminal result and releases capacity |
| `/internal/workers/{id}/drain` | Stops new placement while allowing existing assignments to finish |

`GET /v1/workers` exposes declared/reserved resources and reports. Public job responses include
worker ID, assignment/claim/completion timestamps and bounded result data; assignment tokens are
only returned through internal claim responses.

The worker's in-memory `active` map deduplicates repeated claim responses for the same live parent.
Claims return running work again so a lost claim response is recoverable while that parent lives.
A completed future's report body is cached until acknowledgement. Repeating an identical terminal
report returns the existing job without releasing capacity twice; different results or owners
return 409. Exceptions from normal child execution produce a failed result and release reservations.
Network/5xx control failures are retried by later loop iterations. Auth/schema/ownership 4xx failures
stop the worker for intervention. This is not job re-execution retry or crash recovery.

## ML workloads

`workloads.execute` revalidates the stored payload before allocating tensors. Both kinds construct
a CPU `128 -> 64 -> 8` MLP. Seeded inference generates a fixed batch and repeatedly runs the model
under `inference_mode`, returning a numeric checksum. Training generates features and labels from
a seeded teacher matrix, then performs full-batch SGD with cross-entropy, backpropagation and
parameter updates. It returns loss before and after optimization. Synthetic labels make this
reproducible numerical work; there is no model-quality or real-dataset accuracy claim.

Results include child PID, container hostname, torch version, device and execution timing.
Identical seeds are tested within a fixed runtime; bit-identical outputs across PyTorch versions
or hardware are not promised. Model artifacts are not saved; persistence covers results/metadata.
The API image omits the worker extra. `uv.lock` pins CPU torch from its explicit official index.
The tested worker runtime is Python 3.12; worker extras support 3.12/3.13, while Python 3.14 is
supported only for control-plane code in this project.

## Shutdown and reliability boundary

On SIGINT/SIGTERM the worker first asks the API to set `accepting=false`, then continues claiming
and finishing already reserved assignments, and exits when drained. Compose allows 90 seconds.
The API must remain reachable throughout draining. A forced kill after the grace period can still
strand work. Stop workers before the API for controlled maintenance; a concurrent full `down`
does not promise enough drain time or API availability in every failure case.

Worker reports are periodic observations only. No failure detector, lease expiration, retries,
resource reclamation, or old-registration garbage collection exists yet. An abrupt parent/host crash
can leave jobs assigned/running and reservations held forever. A new parent ID prevents accidentally
adopting the old execution, but it does not repair it. Unexpected process-pool failure can likewise
stop a parent and strand work. Keep this limitation visible until Phase 4.

For a disposable laboratory reset: stop scheduler and workers, keep PostgreSQL/API available to
inspect records, and preserve or export anything needed. Deleting the Compose volume deliberately
erases all jobs and registrations; this is a reset, never a recovery guarantee. No automatic reset
command runs as part of testing. There is no exactly-once execution or failure-resilient at-least-once
delivery guarantee in Phase 2. Assignment tokens constrain completion writes; future retries need
attempt history and a full lease/fencing design.

## Configuration and local commands

| Variable | Default | Meaning |
|---|---|---|
| `MLS_API_URL` | `http://127.0.0.1:8000` | Internal client API URL; Compose uses `http://api:8000` |
| `MLS_CLUSTER_TOKEN` | Known local development value | Shared internal API credential, at least 16 characters |
| `MLS_POLL_INTERVAL` | `0.25` | Worker/scheduler loop pause, seconds |
| `MLS_WORKER_CPU` | `2` | Declared CPU ceiling before discovery constraints |
| `MLS_WORKER_MEMORY_MB` | `1024` | Declared memory ceiling before discovery constraints |
| `MLS_WORKER_CONCURRENCY` | `2` | Child pool and maximum admitted jobs |

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
python scripts/e2e.py
docker compose logs --tail 30 scheduler worker
# Controlled worker shutdown while control plane remains running:
docker compose --profile execution stop worker
```

`docker compose --profile test run --build --rm test` runs PostgreSQL and real CPU tests in an isolated
schema. The existing Phase 1 database is upgraded through migration 0002 without deleting jobs.
The downgrade rejects assigned/running Phase 2 work and otherwise drops Phase 2 result/worker data;
it is destructive and is not a production rollback strategy.

Primary references used: [PyTorch CPU installation](https://pytorch.org/get-started/previous-versions/),
[Python spawned process pools](https://docs.python.org/3.12/library/concurrent.futures.html), and
[PostgreSQL lock ordering](https://www.postgresql.org/docs/17/explicit-locking.html).
