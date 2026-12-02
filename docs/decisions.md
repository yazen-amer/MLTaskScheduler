# Architectural decision log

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
