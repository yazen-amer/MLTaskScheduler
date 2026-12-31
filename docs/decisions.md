# Architectural decision log

## ADR 011 — Separate operational evidence from scheduling authority

Accepted in Phase 6. Use process-local HTTP/assignment counters and latency histograms, plus
database-derived current-state gauges. The database stays authoritative across retries/restarts;
metric snapshots may be incomplete or inconsistent across consecutive queries. Label route
templates/methods/statuses, never job IDs or tokens. A separate registry per app keeps tests
independent. A single API process avoids inventing multiprocess aggregation semantics.

Expose an explicit database_up=0 on scrape failure, protect metrics with the optional public
token, and keep health probes distinct from worker capacity. Structured logs carry request/job
identity without payloads. Internal and public credentials have separate scopes. Bound streamed
bodies and database waits, preserve configured PostgreSQL options, and sanitize failures while
retaining idempotency for unknown commit outcomes. These measures do not implement tenant security,
HA, queue admission or durable audit storage. CI tests the intended hardened single-host deployment
with a separate tmpfs database and real workers; shared-runner timings are not benchmark evidence.

References: [Prometheus naming/cardinality](https://prometheus.io/docs/practices/naming/),
[Python custom collectors](https://prometheus.github.io/client_python/collector/custom/).

Decisions are revisited when measurements or implementation evidence justify a change.

## ADR 001 — PostgreSQL owns state; defer Redis

Accepted in Phase 1. Jobs require durable state and atomic conditional transitions. PostgreSQL
provides both and later supports row-level locking. A Redis queue plus PostgreSQL job table would
require a dual-write recovery protocol or transactional outbox. Start with polling the authoritative
table; measure database load and dispatch delay before adding notifications. Alternative: Redis
Streams as transport, still requiring durable reconciliation. Cost of this choice: polling and a
database bottleneck at larger scale. No distributed scheduling framework is used.

## ADR 002 — Python, FastAPI, synchronous SQLAlchemy, Alembic, psycopg

Accepted in Phase 1. Python supports PyTorch directly; FastAPI gives typed validation and an OpenAPI
contract. SQLAlchemy provides explicit transactions and database portability for fast tests;
psycopg is the PostgreSQL driver. Alembic versions schema changes independently of process startup.
Synchronous handlers avoid blocking an async event loop with database calls; sessions stay per request.
Async SQLAlchemy is a possible throughput optimization, not a prerequisite for correctness.
An alternative Go control plane would add a second language without improving the learning target
enough to justify the integration cost. SQLite is test/developer convenience only, not deployment.

## ADR 003 — Bounded built-in workloads and independent workers

Accepted as a design direction; execution starts in Phase 2. PyTorch CPU inference and small training
jobs will use seeded generated data with no model downloads. This gives genuine numerical work and
reproducible costs on ordinary laptops. Alternatives include external datasets and arbitrary uploaded
code; both add supply-chain, security, storage, and reproducibility concerns. Each worker is an
independent process/container. Child execution processes will isolate CPU work from heartbeat handling.
GPU capacity simulation must never be reported as measured GPU throughput.

## ADR 004 — Conditional transitions and future attempt fencing

Accepted in Phase 1. Queued cancellation uses one conditional UPDATE. SQLAlchemy optimistic version
checks catch stale ORM writes. Checking a state in Python then issuing an unconditional UPDATE is
unsafe under concurrency. Pessimistic row locks are an alternative, useful later for multi-row
capacity reservations. Future attempts need fresh tokens to reject old workers after retry. Neither
versions nor tokens guarantee exactly-once execution. Submission idempotency is deferred to Phase 4.

## ADR 005 — Reproducibility and proportionate tooling

Accepted in Phase 1. Docker Compose supplies local PostgreSQL and API; uv locks Python dependencies;
pytest checks behavior; Ruff provides lightweight formatting/lint checks. Python 3.12 is the container
target. PostgreSQL 17 is an explicit stable major version; image tags are mutable, a documented limit.
Prometheus and GitHub Actions remain selected for Phase 6. Adding them before there is distributed
execution to observe would distract from the foundation. No paid cloud services are required.

## Primary references consulted

- [SQLAlchemy version counters](https://docs.sqlalchemy.org/en/20/orm/versioning.html):
  version checks apply to ORM flushes; bulk updates require separate concurrency controls.
- [PostgreSQL SELECT and locking](https://www.postgresql.org/docs/17/sql-select.html):
  locking clauses for future claims; skipping locked rows is appropriate for queue consumers, not a
  complete cluster capacity reservation design.
- [FastAPI Docker deployment](https://fastapi.tiangolo.com/deployment/docker/):
  build an application container from an official Python base image.

## ADR 011 — Durable attempts, sequenced heartbeat renewal and terminal receipts

Accepted in Phase 4. Every assignment consumes a bounded retry budget and gets a new durable token
and server-timed lease. Heartbeats renew current unexpired attempts, never revive expired ownership,
and reject old sequence numbers. PostgreSQL clock_timestamp is read after locks, avoiding stale
transaction-start timestamps. Recovery retires the entire suspect incarnation and closes/releases
its active work atomically. This can interrupt sibling work but avoids reusing a possibly busy node.
Accepted completion hashes preserve idempotency even after a new attempt begins. A unique job key
and canonical request hash add submission idempotency without a second consistency store.

## ADR 012 — Acknowledged cancellation with dedicated terminable children

Accepted in Phase 4, superseding the reusable-pool part of ADR 007. A running cancellation retains
reservations until the parent stops/joins the child and acknowledges, or ownership expires and the
incarnation is retired. Each attempt now has its own spawned process and isolated atomic JSON result
file. This avoids shared queue corruption and allows one child to be terminated independently. The
cost is repeated interpreter/torch startup, to be measured in Phase 5. Temporary files are not durable
job results; only valid API publication is. Fencing does not imply exactly-once computation or undo
external side effects. Built-in workloads intentionally have no external effects.

## ADR 009 — Compare placement under a shared feasible-priority queue

Accepted in Phase 3. FIFO/first-fit, round-robin and resource-aware best-fit vary worker selection
while sharing priority-descending/FIFO candidate ordering and backfilling. Equal priorities provide
the global FIFO comparison. Priority is non-preemptive. SQL feasibility precedes the batch limit,
fixing the Phase 2 infeasible-prefix starvation bug. Strict head blocking, aging and runtime estimates
would change the experiment; they are not silently mixed into one policy. Remaining priority/large-job
starvation is documented. A pure immutable snapshot interface keeps policy tests separate from locks.

## ADR 010 — Persist rotation and keep measurement scope explicit

Accepted in Phase 3. Round-robin uses a singleton PostgreSQL row locked before workers and committed
with assignments. A UUID cursor handles changing membership more safely than a numeric list index;
it costs another coordination point. Best-fit minimizes normalized residual CPU+memory and uses
reserved capacity, not inaccurate per-job estimates from process-tree RSS. Initial timing baselines
measure only pure selection calls across fixed seeded snapshots with all trials retained. They do not
support a throughput or utilization claim. Full workload benchmarking remains Phase 5.

## ADR 006 — API-mediated assignment with transactional reservations

Accepted in Phase 2. The scheduler and workers have no direct database access. The scheduler calls
a bounded dispatch endpoint; API transactions reserve capacity and assign jobs together. All
multi-row operations lock workers before jobs. This is simpler than a separate message broker and
avoids a queue/database dual write. Cost: a centralized control plane, polling delay, and serialized
placement across the worker table. It is a safe first execution baseline, not the final strategy design.

## ADR 007 — Spawned CPU execution and a separate worker dependency extra

Accepted in Phase 2. Spawned process pools isolate ML runtime state and CPU execution from worker
control polling, reset seeds for each job, and permit concurrent child execution. Threads are an
alternative but share RNG/model runtime state and complicate workload isolation. Starting a fresh
interpreter per job is simpler to bound but repeats import costs. A pool amortizes those costs while
still creating separate execution processes. Parent crashes are not recovered yet. Torch is pinned
to the official CPU wheel index and omitted from API/scheduler images. The worker target uses
Python 3.12; the host's 3.14 control-plane environment does not validate worker execution.

## ADR 008 — Add replay-safe reports now; retain the Phase 4 recovery boundary

Accepted in Phase 2. HTTP responses can be lost during ordinary execution, so registration is
idempotent for one parent UUID, claims replay running assignments, and identical completion reports
release capacity once. An in-memory map prevents the live parent from starting the same assignment
twice. These mechanisms do not survive parent loss. Heartbeat expiry, lease renewal, retry attempts,
crash recovery, submission idempotency, and running cancellation remain Phase 4. A fresh UUID per
parent restart avoids blindly adopting an old registration; stale rows currently require intervention.

## ADR 009 — Batch recovery reads while preserving ownership locks

Accepted in Phase 5. The frozen Phase 4 idle recovery path issues one active-job query per
historical worker. At 128 idle workers, the quiet control records 130 SQL statements; the
candidate records three. Read active jobs and attempts together after taking the existing
ordered worker locks, then group by worker and run the same reconciliation rules. Do not skip
retired workers: inconsistent active ownership still needs repair. This reduces round trips,
not the worker scan or global locking. It is not a proportional end-to-end throughput claim.

## ADR 010 — Keep spawn default; offer measured CPU forkserver startup

Accepted in Phase 5. A real spawn pilot found initialization taking much longer than short
PyTorch computations. Add opt-in `MLS_EXECUTION_START_METHOD=forkserver` for the verified Linux
CPU image. Preload imports and probe the broker before worker registration. Preserve a dedicated
killable process for every attempt; do no model computation in the broker. Separate preparation
cost from per-attempt measurements and use the same backend for every policy in the final matrix.
Windows/other library stacks/GPU execution are not validated. Import side effects, broker failure
and resident memory remain concerns; portable spawn stays default. A reusable pool or direct
fork from the active parent would change cancellation/state-isolation assumptions and is deferred.

## Phase 7: exact recovery snapshot membership

Use PostgreSQL typed UUID-array ANY expressions instead of expanding IN for recovery
snapshots. A 66,000-retired-worker regression reproduced the old parameter limit.
Both workers and attempt tokens use the same path. Keep SQLite IN and preserve the
locked worker set; a broad active-job join could include newly registered owners.
This addresses driver bind count, not history retention, scan cost or global locks.
See docs/audit.md and docs/verification/phase-7.md.
