# Phase 1 architecture and contracts (historical)

This records the Phase 1 design and guarantees. For the implemented Phase 2 lifecycle, worker
protocol, current deployment and remaining failure boundaries, read [execution.md](execution.md).

## Scope

A single-machine, multi-container laboratory with real independent CPU workers. A job executes
on one worker; distributed model training across workers is out of scope. Models and synthetic
input generation will be built in, seeded, and bounded. Real PyTorch operations on synthetic data
are useful reproducible workloads but are not evidence of production model quality.

The benchmark target is scheduler behavior under heterogeneous capacity, contention, and failures.
No Kubernetes, arbitrary user code, object storage, multi-tenant auth, or frontend is needed now.

## Components

The API validates public requests and coordinates short database transactions. Synchronous SQLAlchemy
sessions use FastAPI's synchronous handlers, which run in its thread pool. Each request gets a separate
session; a shared connection pool amortizes connection setup. No training occurs in this thread pool.

PostgreSQL is authoritative for jobs and, later, worker registrations, reservations, and attempts.
The scheduler will be a separate polling process. Initially one scheduler simplifies capacity
reservation; correctness must still reside in transactions rather than an in-memory mutex.
Workers will register capacity, pull only assigned work through internal endpoints, execute in child
processes, and report outcomes. Polling trades dispatch latency and database load for a small,
recoverable control plane. Redis notifications remain an optional optimization, not durable truth.

## Public API implemented in Phase 1

| Method and path | Behavior |
|---|---|
| `POST /v1/jobs` | 201 after commit; `Location` points to job; discriminated inference/training input |
| `GET /v1/jobs/{uuid}` | 200 job snapshot; 404 missing; 422 malformed UUID |
| `GET /v1/jobs?status=queued&limit=50&offset=0` | Array sorted by creation time then UUID; limit 1–200 |
| `POST /v1/jobs/{uuid}/cancel` | Atomic queued cancellation; cancelled repeat is 200; other states 409 |
| `GET /health/live` | Process responds, independent of database |
| `GET /health/ready` | 200 when jobs table is queryable, otherwise 503 |

Validation returns 422. Inputs reject unknown fields, string-valued integers and booleans as
integers. Workloads accept no executable commands or model paths. Read `/docs` for parameter bounds.
Offsets provide simple bounded pages, not a consistent snapshot across concurrent changes; deep
offsets are expensive. Cursor pagination may be justified later. Readiness does not prove the schema
revision is current: migration ordering is the deployment gate.

## Lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: submit and commit (implemented)
    queued --> cancelled: atomic cancellation (implemented)
    queued --> running: placement and attempt (planned)
    running --> succeeded: valid completion (planned)
    running --> failed: final error (planned)
    running --> queued: retryable failure or expired lease (planned)
```

`running`, `succeeded`, and `failed` exist in the schema to define the vocabulary. No public API
can enter them in Phase 1. A later internal state machine must validate each legal transition.
Running cancellation will require a cancellation intent plus acknowledgement; it must not pretend
that marking a row cancelled instantly stops computation. A job groups the request; an attempt
will represent one execution with its own worker and fencing token. Bounded retries belong to Phase 4.

## Current data model and invariants

`jobs`: UUID primary key, kind, status, JSON parameters, integer CPU slots, memory in MiB, GPU slots,
priority (0–100, larger will mean more urgent), UTC creation/update times, integer version, optional
bounded error text. CPU is an integer slot reservation, not a physical utilization measurement.
Requested resources will be placement declarations; observed CPU/RSS metrics must be separate.

Database checks defend minimum resources, enum membership, priority bounds, and positive version.
JSON workload validation and upper resource bounds live at the API boundary. Direct SQL bypasses
those application validations. The queue index is `(status, created_at, id)`; priority-aware queries
may need a different index after query-plan measurement.

SQLAlchemy `version_id_col` guards ORM flushes against stale writers. Bulk updates bypass that
mechanism: `cancel_job` explicitly predicates on `status='queued'` and increments version. All future
bulk transitions must supply their own predicates and version/attempt checks. A new attempt token
is needed for workers: job version alone is not the full lease ownership protocol.

## Submission and cancellation trace

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant D as PostgreSQL
    C->>A: POST inference with bounded parameters
    A->>A: Validate discriminated request
    A->>D: INSERT queued job, version 1; COMMIT
    D-->>A: Commit acknowledged
    A-->>C: 201 + UUID + Location
    C->>A: POST /jobs/UUID/cancel
    A->>D: UPDATE WHERE id=UUID AND status=queued; version=version+1
    A->>D: COMMIT; SELECT current job
    A-->>C: 200 cancelled, version 2
```

If two cancellation requests race, only one can change queued to cancelled; the other reads the
cancelled state and returns it. An ORM writer holding version 1 subsequently fails its flush.
The post-commit read is a current snapshot, not a transaction log entry. Future states must remain
monotonic enough that an intervening transition cannot invalidate the response contract.

## Delivery and failure boundaries

Implemented: successful submission response means the database acknowledged a commit. Durability
depends on PostgreSQL configuration and the host disk; one local volume has no replica or backup.
A commit can succeed followed by a network failure: clients cannot tell whether submission happened.
Blindly retrying creates another job until submission idempotency is implemented.

Planned Phase 4 guarantee: bounded at-least-once attempt delivery while infrastructure recovers,
with a finite retry budget. This is not an unconditional guarantee of eventual success. Expired leases
can cause overlapping execution. Conditional completion checks should prevent old attempts from
overwriting current state, but cannot undo external side effects. Exactly-once computation is not
claimed. Built-in workloads should avoid external side effects and publish results through a
current-attempt conditional update.

The API and PostgreSQL are local single points of failure. A polling scheduler restart should later
reconstruct decisions from durable state. Adding scheduler replicas requires atomically locking
worker capacity as well as job rows; `SKIP LOCKED` on jobs alone cannot prevent oversubscription.

## Planned worker and scheduler interfaces

These are design contracts, not implemented endpoints:

- Worker registration: generated worker ID and incarnation ID, CPU/memory capacity, real/simulated GPU mode.
- Heartbeat: incarnation, monotonically increasing sequence, observed resource usage, active attempt IDs.
- Placement: pure strategy input of queued jobs and worker snapshots; output candidate assignment or none.
  A database transaction rechecks capacity and job state before reserving resources.
- Assignment pull: worker/incarnation plus available slots; response contains attempt token and bounded payload.
- Completion: job ID, attempt token, result/error; accept only the currently owned attempt.
- Lease renewal: worker/incarnation and attempt token; server time determines expiry.

Resource reservation and assignment must commit together. Future locks will use a consistent order
and bounded transactions. Distinguish reserved capacity from observed utilization in all reports.
