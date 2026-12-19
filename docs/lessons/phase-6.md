# Phase 6: seeing failures without leaking data

Read [the runbook](../operations.md), then open `observability.py`, `api.py`, `config.py`, `db.py`,
`compose.ci.yaml`, `scripts/verify_stack.py` and `.github/workflows/verify.yml`. Try the questions
before opening [the answers](phase-6-answers.md). Use one or two sessions at your own pace.

## What changed and why

Correct ownership alone is not enough to operate a system. An operator needs to distinguish a dead
API, a disconnected database, no workers, and jobs that cannot fit. This phase adds structured logs,
Prometheus measurements, bounded request/database waits, optional API authentication and automated
Linux/PostgreSQL/real-CPU verification. It does not turn the laboratory into a highly available service.

## Follow a submission

The ASGI middleware generates a request ID, checks declared/streamed byte counts and wraps send/receive.
FastAPI validates the body and checks the optional bearer token. The service commits its durable job
and returns JSON. Middleware attaches the ID, counts the response by route template/status and records
elapsed seconds. A worker later logs that job's outcome using job/worker IDs. These are different
operations: one request ID is not automatically a trace spanning every process and retry.

Inspect `limited_receive`, `traced_send` and the middleware `finally` block. ASGI messages separate
headers from streamed body chunks; checking Content-Length alone would miss chunked uploads. The
middleware forwards unknown non-HTTP scopes unchanged. If the response already started, an exception
cannot safely be replaced by a second set of response headers. Error messages are generic and raw
exceptions are excluded from logs to avoid exposing SQL parameters and private payloads.

Alternative: log raw requests for easy debugging. That creates privacy, size and injection problems.
Alternative: a tracing service provides richer cross-process context but adds infrastructure and
propagation/lifetime rules. We start with bounded structured fields and durable job identity.

## Counters, gauges and histograms

A counter accumulates events until process restart; a gauge represents a current value that can go
up or down. HTTP attempts/assignments are counters. Jobs grouped by their current durable state are
gauges: cancellation moves counts between groups. They are collected from PostgreSQL so API restart
does not erase the stored job snapshot. This is monitoring, not the source of truth for scheduling.

A histogram counts observations in latency buckets and tracks sum/count. Prometheus estimates p95
from bucket rates; it does not reconstruct every original request duration. Inspect `Telemetry` and
the custom `DatabaseCollector`. A failed DB scrape emits database_up=0 and omits unavailable state,
instead of inventing zero queued jobs. HTTP scrape transport can still succeed while database_up=0.

Every label combination creates a separate time series. Actual UUIDs, tokens or user paths would
create unbounded cardinality. Use route templates, a small method set and state names. UUIDs stay in
logs. A separate registry per app avoids duplicate collector registration when tests construct apps.
The deployment remains one API process; several replicas would require deliberate aggregation rules.

Alternative: increment queue gauges in memory on each request. Retries, restarts and other processes
would cause drift. Database snapshots cost queries and can be inconsistent across consecutive reads;
they are approximate telemetry. At scale, use deliberate retention, indexing/caching and isolation
instead of blindly adding more metrics queries. Reservation and RSS gauges are not CPU utilization.

## Authentication, limits and deployment

A bearer token authorizes whoever possesses it. The public and internal credentials have distinct
scopes and must differ. Health remains unauthenticated. This is a shared-secret gate, not user identity,
tenant isolation or permission delegation. The local API is unauthenticated when the optional token
is empty, so loopback binding matters. A real public deployment also requires TLS and stronger controls.

Request byte limits bound parsing input. Pagination bounds response row count. Neither bounds the
number of durable jobs. Database statement/lock/pool timeouts stop indefinite waits at those boundaries;
they are not end-to-end deadlines. A 503 after a lost commit response does not prove the write failed.
Use submission idempotency and completion replay rather than inventing exactly-once behavior.

Read-only roots, non-root users, dropped capabilities and container memory/CPU limits reduce a process's
reach. Writable /tmp is needed for execution result files. These controls do not isolate individual
jobs from their worker parent and are not a sandbox for arbitrary uploaded code. That API does not exist.

## CI is another environment

The workflow builds from locked inputs, runs SQLite/PostgreSQL/migration/real-PyTorch tests, starts
separate API/scheduler/two workers, submits real jobs, checks authenticated metrics and reservation
release, and preserves logs. It uses an isolated tmpfs database and no development ports/volumes.
Longer CI leases acknowledge shared-runner load; CI times must not become performance claims.
Local host skips are visible; they are completed in Linux rather than described as passes.

Reproducibility is layered: source revision, lockfile, image digest, configuration and actual results.
CI passing once is evidence, not proof against every race or dependency compromise. Inspect the
failure artifacts before rerunning. A green readiness probe does not establish spare worker capacity.

## Questions

1. Why are job counts gauges while HTTP requests are counters?
2. Why can Prometheus up=1 coexist with database_up=0?
3. What happens if job UUIDs become metric labels?
4. Which waiting time does the HTTP histogram measure, and which does it miss?
5. Why check streamed bytes after checking Content-Length?
6. Does a request ID prove one job executed exactly once?
7. What does a 503 tell you about a database commit's outcome?
8. Why protect metrics when API authentication is enabled?
9. What do container memory limits enforce that reservations do not?
10. Why do 120-second CI leases not establish a production recovery guarantee?

Scenarios: (a) readiness is green, queue grows, and live_workers is zero. Explain what to inspect and
why restarting the API may not help. (b) a deployment enables the API token and Prometheus goes down.
Distinguish a scrape-auth failure from database failure without disabling authentication.

Exercise: submit and cancel a job, inspect the two state gauges, then restart only the API. Predict
which counters reset and which durable states remain. Use your own disposable stack.
Debugging exercise: replace the route-template label with the raw path in a disposable branch;
send ten random job IDs and identify which regression test detects the expanded label set.

Checklist: explain every metric's authority/unit/cardinality; trace one request ID; distinguish
health/capacity; describe unknown commit outcome; reproduce the isolated CI stack; list remaining
single points of failure. Teach back: **why is a successful metrics scrape insufficient evidence
that the scheduler can run another job?** Stop before Phase 7.
