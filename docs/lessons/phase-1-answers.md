# Phase 1 — answer guide

Attempt the questions in [the lesson](phase-1.md) first. These are reasoning targets, not scripts.

1. An API handles short control requests; workers consume CPU/memory for long jobs. A process-local
   background task shares API lifecycle and resources, disappears on restart, and does not create
   independent distributed execution or durable ownership.
2. PostgreSQL persists jobs and coordinates transactional changes across processes. An in-memory
   queue lacks both. Adding Redis now creates another state boundary to reconcile without a measured
   need. Polling has costs, which later benchmarks should quantify.
3. A 201 means the job transaction committed and the API returned its representation. It says nothing
   about execution, latency, worker availability, or replication. Database acknowledgement still
   depends on database/host durability settings.
4. The condition is checked at write time, closing the gap after a Python read. Only a currently
   queued row can become cancelled. Repeated cancelled requests are successful without changing version.
5. ORM flushes include the previously read version in their predicates. A mismatched version causes
   a stale-write error. Bulk SQL does not get this protection automatically; cancellation explicitly
   increments version and checks state. This is not yet attempt fencing for workers.
6. `create_all` creates missing objects but is not a versioned upgrade strategy for existing tables.
   Frozen migrations document schema evolution and can be tested/reviewed independently. Downgrades
   may destroy data and are not automatically safe operational rollbacks.
7. A healthy process can have an unavailable database. Separate probes avoid conflating process
   responsiveness with ability to serve durable requests. The readiness query checks table presence
   and connectivity, not every constraint, migration revision, or future write permission.
8. A request declares desired slots. A reservation deducts available placement capacity. Utilization
   measures actual usage over time. An OS/container quota enforces a limit. None implies the others.

## Scenario reasoning

A: Exactly one queued-to-cancelled UPDATE changes the row. Both cancellations return cancelled;
the final version is 2. The ORM writer still holds version 1 and raises `StaleDataError` on flush.
An unconditional SQL update could resurrect the job because it bypasses version protection.
The test uses real PostgreSQL with separate sessions to check cancellation contention.

B: Two jobs may exist, even though the first request appeared to fail. A client-generated key needs
a database uniqueness constraint and a normalized request hash stored with the job in the same
transaction. Same key plus same payload returns the original job; a different payload should return
a conflict. Concurrent submissions must resolve through the unique constraint, not a check-then-insert.
Key scope, retention, and response semantics need explicit design in Phase 4.

C: Strict FIFO can block all subsequent jobs while the impossible job waits. Backfilling allows
smaller jobs to run but may starve a large feasible job. Changing backfilling between strategies
changes queue policy as well as worker selection, confounding a placement comparison.

## Debugging exercise

Without the bulk version increment, cancellation changes status but leaves version 1. The stale
ORM writer's UPDATE still matches version 1 and writes running, incrementing version to 2 itself.
The expected `StaleDataError` does not occur. Database-side state predicates and the shared version
convention are both necessary to make these particular write paths cooperate. Future worker updates
will additionally need current-attempt ownership checks.
