# Scheduler interview answer guide

Try [the prompts](interview-guide.md) first. These outlines are examples, not the
only correct answers. Use real code names and your own phrasing.

## Architecture

"I wanted to understand how a durable job moves from an API to separate ML workers.
The API stores jobs in PostgreSQL. A scheduler asks it to assign work using resource
reservations; workers pull assignments and run bounded CPU PyTorch jobs in separate
children. The hard part was handling a worker that disappears and later returns.
Leases and attempt tokens fence authoritative results, while retries can still
cause duplicate computation. I verified this with PostgreSQL concurrency tests,
real local workers and fault injection. It's a single-host lab, not a production
cluster." A good follow-up picks one transaction or failure trace to explain.

PostgreSQL keeps queue state, attempts and capacity in one transaction. A second
queue store would add a dual-write/notification consistency problem, often requiring
an outbox. Submission success means the job is durable, not already executing.

## Transactions

DB row locks synchronize independent API processes; a local Python lock cannot.
Placement updates assignment, reservation, Attempt and RR cursor atomically.
Workers are locked in stable order before jobs. A cancellation owner read is
discovery: it locks and rechecks before acting, retrying if the owner changed.
READ COMMITTED statements may see newly committed rows, so a locked snapshot must
remain explicit. SQLite checks ordinary transitions; PostgreSQL tests actual locks.

Concurrent submissions rely on a unique key plus canonical request comparison.
Completion/replay checks current ownership and the durable accepted-report receipt.
The receipt prevents another capacity release after a lost HTTP response.

## Scheduling

Priority descending then creation/UUID decides job order; policy chooses feasible
workers. Backfill can place later jobs when an earlier one doesn't fit. RR spreads
placement opportunities, not measured CPU time. Best-fit tries to reduce leftover
declared capacity but has no universal optimality/fairness proof. A large/high-priority
job can block or starve others depending on policy and arrivals. Aging needs a
specified fairness experiment. GPU claims require device discovery/isolation and
real execution; this project verifies CPU only.

## Recovery

The DB clock after acquiring locks determines authoritative validity. Local
monotonic request-start timing creates a conservative deadline despite wall-clock
changes and network latency. A heartbeat response does not let an old incarnation
revive after retirement. Expiry of a worker or owned attempt retires its incarnation,
closes attempts and permits eligible retries elsewhere. A late current-token check
prevents stale new results. It cannot undo external side effects or physically
stop a paused machine. Retry budgets/backoff bound attempts, not all queue lifetime.

## Cancellation and processes

A running job becomes cancelling until stop/join acknowledgement or ownership
expiry. A child that has not been joined may still use resources, so premature
capacity reuse is unsafe. Each result file has one child owner and atomic publication;
the DB result remains authoritative. Spawn is portable and clean but repeatedly
imports PyTorch; Linux forkserver can amortize imports, with broker preparation
included in experiments. Neither makes arbitrary user code safe.

## Measurement

Inference evaluates without gradient updates; training changes weights using a
loss and optimizer. Seeds improve reproducibility but don't make heterogeneous
hardware numerically identical. Slot declarations are reservations, not actual
utilization. End-to-end throughput includes startup, queueing, execution and control
overhead. The 130 -> 3 query / 171.79 -> 10.54 ms result is a controlled idle-recovery
measurement at 128 workers. It does not establish a comparable job speedup.
Failures and interruptions remain evidence; only valid fault trials support
recovery-time claims. Small sample percentiles are descriptive.

## Operations

Liveness says a process responds; readiness checks its required dependency.
Durable-state gauges can survive API restart via fresh DB reads, but cost queries.
Route-template labels bound metric cardinality; UUIDs belong in logs. Histograms
estimate quantiles from buckets. DB scrape failure emits unavailable state rather
than invented zero work. A timeout does not prove a write failed; retry using
idempotency/receipts. Public tokens are optional shared-secret gates, not tenant
identities. TLS, credential lifecycle, permissions, quotas, backups and per-job
isolation are additional deployment work.

## Scaling

The audit fix replaces growing bind counts with typed arrays while keeping exact
locked snapshot membership. History scans, arrays and locks still grow. Retention
must preserve attempts/receipts for the documented retry/replay horizon. Bounded
partitions need progress and recovery-lag guarantees and the existing lock order.
API replicas help an API-process outage but share the DB and host. Replication
requires failover fencing and tested restore. A throughput experiment should hold
capacity/workload constant and record lock waits, RSS, recovery lag and outcomes;
an availability drill should kill the chosen component and measure user-visible
impact against an explicit objective.
