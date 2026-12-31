# Phase 7 engineering audit

Reviewed December 30, 2026. Scope: the current CPU, single-host Docker laboratory.
This is a source/invariant review and regression exercise, not a penetration test,
formal proof, production availability certification or multi-host load test.

## Finding fixed: recovery fails after sufficient worker churn

Recovery locks all Worker rows, including retired incarnations. Its old expanding
`IN` lookup supplied one bind per historical UUID, plus status binds. A database
with 66,000 retired workers reproduced a psycopg failure: the parameter count must
be between 0 and 65535. Dispatch calls recovery first, so enough accumulated history
could stop new placement even with no active jobs. Severity: high availability risk
under sustained churn, not an observed incident in the small demonstration.

The fix uses PostgreSQL `= ANY(CAST(:snapshot AS UUID[]))`, one parameter for each
locked snapshot. Both the worker membership lookup and attempt-token lookup use
this path. SQLite retains `IN`. The worker snapshot stays exact: querying *all*
active jobs instead could include a worker registered after the initial lock scan.
That would break the in-memory owner map and the lock-order reasoning.

The new PostgreSQL regression inserts 66,000 retired rows, recovers, and checks the
row count. It failed before the fix. Existing recovery, stale-report, cancellation
and concurrency checks remain relevant; this test does not simulate 66,000 active
workers. Large UUID arrays still cost memory/network bytes. Recovery still scans
and locks historical workers; retention and bounded partitioned recovery remain
necessary before a large deployment.

[PostgreSQL's documented limits](https://www.postgresql.org/docs/17/limits.html)
include 65,535 query parameters. Evidence and final checks: [verification](verification/phase-7.md).

## Invariants reviewed

| Area and code | Required invariant | Evidence / remaining exposure |
| --- | --- | --- |
| `cluster.py`, `recovery.py` | Worker locks precede job locks; multiple workers use stable UUID order | PostgreSQL concurrency tests; no proof that future code preserves this |
| Dispatch and models | Reservation, assignment token, attempt and RR cursor commit together | Capacity/concurrent-dispatch tests; declared resources are accounting, not process measurements |
| Completion/recovery | Only current live ownership publishes a new result; release capacity once | Expiry, replay and stale-token tests; external side effects remain outside fencing |
| Worker heartbeat loop | Stop reporting/executing after conservative lease-safety deadline | Existing request-start monotonic accounting and fault tests; OS pauses/network delay still cause duplicate computation |
| Cancellation | Running work stays cancelling until stop/join acknowledgement or retirement | Child termination and delayed-report tests; process death may lose local output |
| Submission | Same key plus canonical request returns one durable job | DB unique constraint/concurrent tests; keys are global, not tenant scoped |
| API/operations | Bounded bodies and DB waits; tokens excluded from logs; metrics labels bounded | Phase 6 tests and real-stack verification; no tenant identity, TLS, arbitrary-code sandbox or rate limit |
| Measurement | Separate policy-call, SQL, worker startup and end-to-end effects | Phase 5 all-trial records; one host and small samples limit generalization |

No additional critical ownership defect was established in this review. That is a
bounded review result, not a claim that all bugs have been eliminated. Retired-worker
and attempt retention are known unbounded data growth, now documented rather than
hidden behind a claim of constant-time recovery.

## Scaling and single points of failure

| Component | Failure effect today | Next design step and tradeoff |
| --- | --- | --- |
| One PostgreSQL instance/volume | Authority unavailable; API writes/claims fail; worker leases eventually expire | Backups plus tested restore first; managed replication/failover needs recovery objectives, fencing and failover drills |
| One API process | Submission and worker control stop | Multiple stateless API replicas behind a proxy; coordinate metrics and DB pool budgets; schema changes remain coordinated |
| One scheduler loop | Queued work stops being assigned; existing workers can continue while API works | Standby loop can use current transactional locks, but redundant dispatch adds contention; establish leader/shard ownership before scale |
| One physical machine | All local containers fail together | Multiple hosts and independent failure domains; current measurements do not establish that behavior |
| Global recovery scan | Churn grows lock duration, Python objects and DB work | Retain/archive safely and process stable ownership partitions; preserve worker-before-job order and at-least-eventual recovery |
| Full candidate scan / batch 64 | DB reads and policy work grow with queue/worker counts | Measure query plans and lock waits, index actual access paths, partition pools; limits may change fairness |
| Static declared capacities | A child can use more CPU/RSS than requested | Per-job isolation/quotas and actual telemetry; worker container limit protects the host boundary, not each job |
| Priority/backfill | Low priority or large jobs can starve | Aging/reservations with an explicit fairness experiment; throughput may decrease |

Adding API replicas does not remove the database bottleneck. Adding retries does
not create availability when every replica shares the same dead host. Restoring a
backup is not equivalent to transparent failover. These distinctions are useful
interview answers because they name both the boundary and the next experiment.

## Three resume bullets, with defensible evidence

Use only if you can explain the linked implementation and measurements yourself.

1. Built a PostgreSQL-backed ML workload scheduler with independent CPU PyTorch
   workers, transactional resource reservations, three placement policies and
   priority-aware backfilling; verified concurrent execution in local Docker workers.
2. Implemented execution leases, fenced result publication, bounded retries,
   idempotent submission and acknowledged cancellation; validated worker-loss
   recovery with real fault-injection runs and PostgreSQL concurrency tests.
3. Reduced idle-recovery SQL reads from 130 to 3 at 128 synthetic idle workers
   through batched snapshot reads; a controlled local experiment reduced median
   recovery-call time from 171.79 ms to 10.54 ms. Added Prometheus, structured logs
   and isolated CI with real CPU jobs.

Evidence: [Phase 3](verification/phase-3.md), [Phase 4](verification/phase-4.md),
[Phase 5](verification/phase-5.md), [Phase 6](verification/phase-6.md).
The last bullet describes an idle recovery call, not a 16x distributed job speedup.
If resume space is tight, keep the SQL counts and omit the timing rather than
removing the experiment's scope. Do not claim Kubernetes scale, GPU execution,
exactly-once computation or production customers.
