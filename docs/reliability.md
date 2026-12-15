# Phase 4 reliability contract

This supersedes the pre-recovery boundaries in the Phase 1–3 documents. PostgreSQL owns jobs,
worker incarnations, attempt history, leases, retry eligibility, and idempotency keys. Neither
heartbeat traffic nor an in-memory task map is an alternative source of durable ownership.

## What is actually guaranteed

- A successful submission response follows a committed job row. Repeating a valid `Idempotency-Key`
  with the same normalized payload returns the same job; a different payload returns 409. Concurrent
  duplicates are resolved by a database unique constraint, not only a Python check.
- An execution report can change state only for its current worker/token, before both worker and
  attempt leases expire. Accepted reports have durable payload-hash receipts. Identical retries do
  not release capacity twice, even after a newer attempt starts; different reports conflict.
- A job receives at most its `max_attempts` assignments, default three, bounded to one through five.
  Retryable failures and lost ownership retry with backoff while budget remains. Assignment counts
  as an attempt even if the worker never starts computing. Exhaustion produces terminal failure.
- Assignment/reservation, terminal report/release, and expiry/requeue/release are each transactional.
  Row locks and ownership checks prevent duplicate state transitions under concurrent requests.
- Computation can run more than once and can overlap after a partition or paused process resumes.
  Fencing protects database publication, not physical execution or external side effects. There is
  **no exactly-once execution guarantee** and no unconditional guarantee of eventual success.

Delivery is durable and retrying, with finite budgets. Progress requires an operating database,
API, scheduler, feasible available resources and workers. An infeasible job can remain queued;
repeated failures can exhaust the budget before any successful computation. Built-in workloads
have no external side effects and only publish their result through the ownership-checked API.
Arbitrary code, external payment/file mutations and a transactional outbox are outside this scope.

## Worker identity, heartbeats and leases

Each parent start generates a fresh UUID, serving as its incarnation ID. A retired ID can never
be reactivated by registration or heartbeat. The worker hostname is display metadata, not identity.
Registration gives the incarnation a server-timed expiry; the first heartbeat must arrive before it.

`POST /internal/workers/{id}/heartbeat` accepts a strictly increasing integer `sequence`, observed
RSS, and up to 64 active attempt tokens. It updates the worker deadline and renews only current,
unexpired attempts named in the payload. A stale sequence returns 409 without extending deadlines.
An expired attempt cannot be revived by a fresh sequence. The legacy resource-report endpoint
updates telemetry only, never ownership, and rejects expired/retired workers.

Server lease time is read from PostgreSQL `clock_timestamp()` after ownership locks. PostgreSQL's
`CURRENT_TIMESTAMP` is the transaction-start time and could be stale after waiting on a row lock.
SQLite normalizes timestamps only for fast local tests; concurrency evidence comes from PostgreSQL.
Centralizing time avoids trusting worker clocks, but database wall-clock jumps can still affect
detection delays. A timeout indicates suspected loss, not proof of a crashed machine.

Heartbeats return valid ownership and cancellation tokens plus a conservative control interval.
The parent measures acknowledgement age from request-start time with its monotonic clock. It stops
its children if ownership is rejected or timely control is lost. This is fail-closed best effort;
OS suspension, a forced kill or an uncooperative machine can prevent prompt physical termination.
The server still rejects expired execution reports.

## Attempts, recovery and retry accounting

`Attempt` stores a fresh UUID token, job/worker IDs, monotonically increasing per-job number,
assigned/running/terminal state, timestamps, deadline, error and optional accepted-report hash.
Public `GET /v1/jobs/{id}/attempts` exposes history without publishing assignment tokens.
The job row carries the current token, attempt count, budget and next eligible time.

Every dispatch tick first runs recovery; `/internal/recover` exposes the same reconciliation step.
Recovery locks worker rows in UUID order, then their active jobs. If a worker deadline or any owned
attempt deadline expires, the entire incarnation is retired. All its assigned/running work is
closed and released once, then requeued or failed according to budget. A cancelling job is finalized
cancelled instead of retried. Another live incarnation may receive the retry with a fresh token.

Retiring the entire incarnation avoids recycling capacity on a node that might still be running
old children. It does not eliminate physical overlap across old/new incarnations on a shared host.
Recovery is idempotent and safe under concurrent reapers. It is centralized and scans historical
worker rows; retention, bounded reaper batches, query plans and higher-scale coordination remain
limitations for later phases. No new service or message broker is required.

Backoff is `min(30, retry_backoff_seconds * 2 ** (attempt_count - 1))`, stored as a server timestamp.
Dispatch filters retry eligibility before the existing priority/feasibility batch limit. Normal
workload validation/errors are terminal unless explicitly retryable. Child abnormal exit and execution
timeout are retryable; Python OSError/TimeoutError are classified retryable by the built-in child.
Other deterministic workload exceptions fail immediately. Retry does not mean eventual success.

```mermaid
sequenceDiagram
    participant A as Worker A
    participant API as API / PostgreSQL
    participant S as Scheduler
    participant B as Worker B
    A->>API: claim attempt 1, token X
    Note over A: parent crashes or is paused
    S->>API: dispatch tick runs recovery
    API->>API: expire X, retire A, release and requeue atomically
    S->>API: assign attempt 2, token Y, on B
    B->>API: valid completion Y
    API->>API: succeed and release B's reservation
    A->>API: delayed completion X
    API-->>A: 409; current state is unchanged
```

## Cancellation is a protocol

| Current state | Cancellation behavior |
|---|---|
| queued | Immediately cancelled; no active execution reservation |
| assigned | Lock owner/job and cancel/release before any valid claim can start it |
| running | Persist `cancelling`; keep the reservation while the child may still compute |
| cancelling | Repeat the same intent without another transition |
| cancelled | Return the existing terminal job |
| succeeded/failed | 409; terminal results cannot be rewritten as cancellation |

The parent receives cancellation intent, terminates and joins that attempt's child (escalating to
kill when needed), then acknowledges `cancelled`. Only then does the API release its reservation.
A success report racing cancellation is accepted only if its transaction wins before the intent.
Otherwise it conflicts and the parent follows the cancellation path. If the worker is lost while
cancelling, expiry finalizes cancellation and retires the incarnation; that is not proof an external
side effect stopped. The API response remains `cancelling` until acknowledgement or reconciliation.

Cancellation first discovers the owner, then locks worker before job. It validates that ownership
has not changed and restarts discovery if needed. It never takes a newly discovered worker lock
while already holding the job lock, avoiding a reverse lock order against claim/recovery.

## Terminable execution children

Each attempt now uses a dedicated spawned `multiprocessing.Process`, bounded by the same resource
reservations and worker concurrency. A shared reusable process pool cannot safely terminate one
running task independently. Per-attempt processes make cancellation and ownership-loss cleanup
straightforward but repeat Python/torch import costs; Phase 5 must measure this regression/trade-off.

The child writes a bounded JSON report to its own temporary file and atomically renames it when
complete. The parent reads only the completed file after child exit, caches its report until API
acknowledgement, and deletes the directory after cleanup. There is no shared queue/pipe to corrupt
when terminating a sibling. Temp files are not durable results; parent loss before publication
leads to a lease retry. Built-in jobs spawn threads, not untracked descendant processes.

An execution timeout (default 120 seconds, including startup) stops the child and reports a bounded
retryable failure. Abrupt parent/host loss is detected by server expiry instead. Graceful worker
drain still stops admission and finishes already reserved work while maintaining heartbeats.
Shutdown needs a reachable control plane; failures fall back to ownership expiry.

## Submission idempotency

The optional `Idempotency-Key` header accepts 1–128 ASCII letters, digits, dots, underscores,
colons and hyphens. Hashing uses canonical JSON of validated fields including filled defaults,
resource requests, priority and attempt budget. Same key/same payload returns 201 and the original
Location; same key/different payload returns 409. Without a key, submissions remain distinct.
Keys are global to this unauthenticated local API and retained with their jobs; there is no TTL.
Production multi-tenant scoping and admission/authentication remain Phase 6 concerns.

## Configuration and upgrade

| Setting | Default | Purpose |
|---|---:|---|
| `MLS_WORKER_TIMEOUT_SECONDS` | 30 | Incarnation expiry after latest heartbeat |
| `MLS_JOB_LEASE_SECONDS` | 30 | Assignment/renewal deadline |
| `MLS_RETRY_BACKOFF_SECONDS` | 1 | Exponential backoff base, capped at 30 seconds |
| `MLS_HEARTBEAT_INTERVAL_SECONDS` | 1 | Worker renewal interval |
| `MLS_EXECUTION_TIMEOUT_SECONDS` | 120 | Child runtime/startup limit |

API owns lease/backoff values; Compose forwards the first three. Parent guard time is returned by
the API. Short test leases can cause false suspicions under load; they are not production defaults.

Before migration 0004, stop the scheduler and drain Phase 3 workers with the API still reachable.
Migration refuses assigned/running legacy work rather than guessing ownership history. Existing
terminal/queued jobs and results are preserved; old worker registrations are retired. Historic
pre-Phase-4 jobs have no fabricated attempt records. The `cancelling` enum also widens status storage.
Downgrade requires no active work and deletes Phase 4 attempt/idempotency data; it is destructive.

```powershell
docker compose --profile execution stop scheduler
docker compose --profile execution stop worker
docker compose --profile execution up --build -d --scale worker=2 --wait
docker compose --profile test run --build --rm test
python scripts/e2e.py
# This deliberately pauses/kills the current lab workers; do not run against shared workloads:
python scripts/faults.py
```

The fault script validates worker container labels/project directory before pausing/killing, and
unpauses in cleanup. Run verification serially on one laptop to avoid conflating test load with
normal execution. Raw observed recovery intervals are not a multi-trial performance benchmark.

Primary references: [PostgreSQL date/time semantics](https://www.postgresql.org/docs/17/functions-datetime.html)
and [Python process termination caveats](https://docs.python.org/3.12/library/multiprocessing.html).
