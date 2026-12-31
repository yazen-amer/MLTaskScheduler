# Complete scheduler interview guide

Use this after the seven phase lessons. Explain each prompt aloud before opening
[the answer guide](interview-answers.md). Aim for a clear two-minute answer, then
follow the source when challenged. The mock is in [a separate practice sheet](mock-interview.md).

## 1. Project and architecture

Start with a person submitting a bounded inference/training job and wanting a
durable result. Identify client, API, PostgreSQL, scheduler loop, worker parent
and child. Draw the trust/ownership boundaries. Why does only the API need DB
credentials? Why is the queue durable but a local child result file temporary?
What does a successful HTTP submission prove about execution?

Follow-up: why PostgreSQL rather than Redis plus PostgreSQL? What new cross-system
failure appears if queue state and job state are stored independently?

## 2. Database and concurrency

Trace queued -> assigned -> running -> succeeded, including Attempt creation and
resource counters. Name the atomic commit. Explain row locks versus a Python
mutex, stable worker ordering, the round-robin cursor and cancellation's unlocked
discovery/revalidation loop. What does READ COMMITTED let a later statement see?
Why is SQLite insufficient evidence for PostgreSQL lock behavior?

Follow-up: two dispatch requests choose the last slot; two submissions use the same
idempotency key; two completion reports race. What DB invariant resolves each?

## 3. Policy, resources and fairness

Separate queue order from worker choice. Describe priority/time/UUID ordering,
backfilling, FIFO first-fit, durable RR and best-fit scoring. Give a two-worker
example where fragmentation changes placement. Explain the candidate limit and
why infeasible jobs must be filtered before applying it. Is fairness guaranteed?

Follow-up: GPU capacity is always zero here. Why would putting `gpu=1` in a row
not establish real GPU scheduling? How would aging affect throughput?

## 4. Ownership and failure recovery

Explain worker incarnations, heartbeat sequences, DB-time lease checks, current
attempt tokens and whole-incarnation retirement. Why use monotonic time locally
but database time for authority? What happens if a worker pauses longer than a
lease? Distinguish duplicate execution from duplicate committed result publication.

Follow-up: lost heartbeat response, late completion, crash after compute before
report, report commit followed by lost response, exhausted retry budget. Which
events can you safely retry, and with which identifier?

## 5. Cancellation and child processes

Why are separate children easier to terminate individually than reusable pool
tasks? Explain stop/join, cancelling state, result-file ownership and expiry.
Describe the spawn default versus optional Linux CPU forkserver and its import
preparation. Why include preparation in startup comparisons?

Follow-up: cancellation arrives while a child writes its result; parent dies;
old child is still running after a replacement begins. What is guaranteed?

## 6. ML execution and measurement

Explain CPU inference versus training, bounded parameters, seeds, thread budgets,
checksums/losses and why resource declarations differ from observed CPU/RSS.
Describe workload manifests and arrival/assignment/start/finish timestamps. What
does each timer include? Explain one negative or inconclusive result honestly.

Follow-up: quote the idle recovery optimization with scope. Why did 130 -> 3 SQL
queries matter? Why don't shared-host container trials prove multi-host scaling?
Why must interrupted recovery attempts stay in the record?

## 7. Operations and security

Explain liveness/readiness, structured logs, route-template labels, counters,
durable-state gauges, histogram quantiles and a failed database scrape. Describe
body limits, DB waits, distinct optional public/internal tokens and container limits.
What happens if the API reports 503 after a committed submission?

Follow-up: how would you rotate secrets, authenticate tenants, isolate untrusted
code and expose this publicly? Identify missing work rather than claiming the
development bearer token solves those requirements.

## 8. Audit and scaling

Reproduce the worker-history parameter bug on paper. Explain why one array bind
does not make recovery O(1). Propose safe retention and bounded recovery without
losing the worker-before-job lock order or abandoning expired work forever.
Identify API, DB, scheduler and physical-host single points of failure.

Follow-up: pick one availability objective and one throughput objective, then
name an experiment and failure drill for each. Which project feature would you
remove if the workload were small enough for a simple process queue?

## A useful answer pattern

Give a concrete trigger, the invariant, the chosen mechanism, an alternative with
its cost, and the evidence/limit. For instance, "a paused worker can return after
reassignment" is clearer than "the architecture is resilient." If you don't know,
say what you would inspect or test. Do not invent experience running this for users.
