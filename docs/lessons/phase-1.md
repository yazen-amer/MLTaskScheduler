# Phase 1 lesson — From HTTP request to durable job

Budget: 75–85 minutes. You need Python, SQL basics, and familiarity with HTTP. Start the local
Compose stack using the README. No distributed workers exist yet; this lesson explains the
control plane that later execution depends on.

## 0–10 minutes: conceptual overview

The **control plane** records what should happen and who may do it. The later **execution plane**
actually runs tensor operations. A job is a durable request, not a Python function still waiting
inside the API process. This distinction lets the API restart without intentionally losing its queue.

A **transaction** is a group of database operations committed together or rolled back. A **race**
happens when interleaved requests invalidate assumptions made by another request. An **atomic
conditional update** checks a condition and writes the new value as one database operation.
An **optimistic version check** lets a writer proceed only if no one has changed its row since it
was read. A **migration** is a versioned change to database structure, separate from the rows inside it.

Keep three boundaries in mind:

1. Validation decides whether a request is well formed, not whether cluster capacity is available.
2. A commit proves database acceptance, not that a worker ran a job.
3. Preventing a stale result from changing state does not prevent duplicate computation.

Read the diagram and lifecycle in [architecture.md](../architecture.md). Explain aloud which parts
currently run and which parts will be separate processes later.

## 10–35 minutes: guided walkthrough

### Component 1: typed API boundary

Problem: arbitrary input can create unbounded work or ambiguous requests. `schemas.py` uses a
discriminated union: `kind` chooses inference or training, then the corresponding bounded parameter
model validates the payload. `create_app` in `api.py` maps HTTP routes to service functions and
converts domain errors to 404/409 responses. Each route gets a session from `session_dependency`.

Why this implementation: FastAPI supplies validation and OpenAPI from the same declarations.
Alternative: hand-written dictionaries and manual checks, which risk contract drift. Strict integer
validation deliberately rejects `"2"` and `true` where an integer is expected. This is less permissive
but easier to reason about. Nested schemas reject unknown fields instead of silently ignoring typos.

Failure/scaling: validation does not authenticate users, enforce runtime RAM limits, or cap queue
length. A flood of valid requests still fills storage. Sync handlers use a thread pool, and each
request owns a session; the pool/database eventually bounds concurrency. CPU training in these
handlers would consume the API's capacity, so it belongs in workers.

Inspect `Resources`, `InferenceParameters`, `TrainingParameters`, `JobSubmission`, and the `submit`
route. Interview focus: why use a discriminated union; why not run training inside a background task?

Predict whether these bodies succeed before trying them in `/docs`:

```json
{"kind":"training","parameters":{"epochs":3}}
{"kind":"inference","parameters":{"epochs":3}}
{"kind":"inference","resources":{"cpu":true}}
```

### Component 2: durable job store and schema history

Problem: in-memory queues vanish on restart and do not coordinate independent processes.
`models.Job` maps a job to one database row. `db.make_session_factory` gives each operation a
transaction context. `submit_job` adds the row, commits, then reloads server-facing data before
returning. PostgreSQL owns state; the API does not maintain an additional authoritative queue.

Why this implementation: relational transactions will later join job assignment with capacity
reservations. Redis plus PostgreSQL would require keeping two durable views consistent. SQLite
offers cheap tests but differs in locking and timestamp representation; the PostgreSQL tests must
verify database-specific behavior.

The initial migration explicitly declares columns and constraints. It does not import current model
definitions because future model edits must not change what an old migration does. Alembic tracks
the applied revision. `compare_metadata` in the tests catches drift between migration and models.

Failure/scaling: PostgreSQL and its single local volume are failure points. Lost disk means lost
jobs without backups. A lost HTTP response after commit makes submission outcome ambiguous. The
index helps status/creation-order scans, but deep offset pages and an unlimited queue grow costly.
Stored resource requests are not yet resource reservations.

Inspect `db.py`, `models.Job`, `service.submit_job`, `migrations/env.py`, and `0001_jobs.upgrade`.
Interview focus: why commit before returning; what happens if the client times out after commit?

### Component 3: cancellation and stale-write protection

Problem: two requests can both read `queued` and then make incompatible changes. `cancel_job` issues
an UPDATE whose WHERE clause requires both the ID and queued status. The database decides whether
the transition is still valid at write time. It increments version only on the successful transition.
After commit, it reloads the job: cancelled is successful even when another request cancelled first;
missing is 404, another state is 409.

Why this implementation: it avoids a separate lock round-trip for a single-row transition.
Alternative: `SELECT FOR UPDATE`, useful later when reserving resources across multiple rows.
Checking in Python and writing unconditionally would have a gap between check and write.

`version_id_col` adds a version predicate to ORM flushes. If a stale ORM object tries to update a
cancelled row, its previous version no longer matches and SQLAlchemy raises `StaleDataError`.
Bulk UPDATE statements bypass this automatic check, so cancellation supplies its own condition
and version increment. This is an engineering convention future transition code must maintain.

Failure/scaling: a future unconditional SQL write can still break the invariant. Cancellation cannot
stop an already running process; that needs a protocol. Contention serializes writes to a hot row;
the approach does not eliminate database locking. Retry attempts will need tokens identifying the
current execution owner; a version counter alone does not establish a full worker lease protocol.

Inspect `cancel_job`, `Job.__mapper_args__`, `test_stale_orm_update_cannot_overwrite_cancel`, and
`test_postgres_migrations_and_concurrent_cancel`. Interview focus: why atomic UPDATE; where does
automatic version protection stop working?

### Component 4: deployment and health boundaries

Problem: a process can start before its database is usable or schema is installed. Compose starts
PostgreSQL, waits for its health check, runs a one-shot migration, then starts the API. Liveness
checks that the API responds; readiness checks that the job table can be queried. A volume keeps
database data across container recreation. The Dockerfile installs locked dependencies and runs
as an unprivileged user.

Why this implementation: Compose reproduces the local topology without requiring cloud infrastructure.
Alternative: manually start local services, which increases setup variation, or Kubernetes, which
adds operations work before core behavior exists. Migrations run once as a deployment step, not in
every API process. Version-tagged base images are simpler but mutable; only Python dependencies
are fully locked here.

Failure/scaling: readiness is a shallow query, not proof every future database operation works.
The Compose setup does not provide failover or backups. Multiple API replicas must share the same
database; migration coordination becomes a deployment responsibility. More replicas cannot fix a
saturated database.

Inspect `Dockerfile`, `compose.yaml`, `api.ready`, and `api.lifespan` (which disposes owned connections
on shutdown). Interview focus: why separate liveness/readiness; why not let each replica migrate?

## 35–45 minutes: execute and narrate a trace

Use the README PowerShell example. Record the job ID, `status`, `version`, and `created_at`.

1. The inference discriminator selects `InferenceJob`; default seed becomes zero.
2. `submit` calls `submit_job` with a per-request session.
3. SQLAlchemy creates a UUID, timestamps, queued status, and version 1 during insertion.
4. PostgreSQL checks constraints and acknowledges COMMIT.
5. The API reloads and serializes the row, returns 201 and its Location.
6. Cancellation matches queued status, sets cancelled, and increases version to 2.
7. Repeating cancellation matches zero rows, then reads cancelled and returns 200 at version 2.
8. Restart the API with `docker compose restart api`; read the same job again. Its state survives
   because it belongs to PostgreSQL, not the API process.

Point to the precise line where durable acceptance occurs. Then imagine the connection disappears
between steps 4 and 5. Explain why the client cannot safely infer that no job exists.

## 45–60 minutes: interview questions — attempt without answers

1. Why separate an API control plane from ML execution? What would a FastAPI background task lose?
2. Why choose PostgreSQL over a process-local queue? Why defer Redis?
3. What is the meaning of a 201 submission response in this phase? What does it not establish?
4. Why does `cancel_job` put queued status in the UPDATE predicate?
5. What exactly does SQLAlchemy's version counter protect, and which write path bypasses it?
6. Why use migrations rather than calling `Base.metadata.create_all()` at startup?
7. Why keep separate liveness and readiness endpoints? What does readiness still fail to prove?
8. How do integer CPU requests differ from measured utilization and from an enforced CPU quota?

Scenario A: clients A and B cancel simultaneously while another session holds a queued job at
version 1. Predict the final version and what happens when the stale session later flushes running.
Would an unconditional bulk SQL update behave the same way?

Scenario B: PostgreSQL commits a submission, but the API process dies before returning. The client
retries. How many jobs may exist now? Propose an idempotency-key design, including what to do when
the same key is reused with a different payload. Do not implement Phase 4 yet.

Scenario C: the oldest queued job asks for more memory than any worker will ever have. What does
strict FIFO do to smaller jobs behind it? Why must benchmark reports specify the backfilling rule?

Write your answers before opening [the separate answer guide](phase-1-answers.md).

## 60–75 minutes: short debugging exercise

Prediction first: suppose an engineer removes `version=Job.version + 1` from `cancel_job` while
leaving ORM version protection enabled. Does the stale-update test still pass? Why?

Optionally make only that edit locally, run the stale-update test, observe the failure, then restore
the original line and rerun it. Do not commit the broken variant. This small exercise demonstrates
why bulk updates and ORM version checks must follow the same version convention.

```powershell
uv run pytest -q --basetemp=.test-tmp -k stale_orm
```

If you prefer not to edit, draw both SQL predicates and predict affected row counts.

## 75–85 minutes: explanation checklist

- [ ] I can trace a submitted request through validation, session, INSERT, COMMIT, and response.
- [ ] I can state exactly what Phase 1 implements and why jobs do not execute yet.
- [ ] I can distinguish a database transaction from an HTTP request.
- [ ] I can explain a concurrent cancellation without saying “Python runs one thing at a time.”
- [ ] I can distinguish ORM version checks from conditional bulk SQL updates.
- [ ] I can explain the lost-response duplicate-submission window.
- [ ] I can explain why SQLite tests and PostgreSQL integration tests serve different purposes.
- [ ] I can explain why migrations are separate from service startup.
- [ ] I can distinguish requested resources, reserved resources, measured usage, and quotas.
- [ ] I can name the current single points of failure and avoid an exactly-once claim.

Before Phase 2, explain these in your own words: why PostgreSQL is the sole authority, why
cancellation is a database predicate rather than a Python-only check, and what a successful
submission guarantees if the API immediately crashes. Share your answers for feedback; gaps should
guide your next review rather than be covered by memorized terminology.
