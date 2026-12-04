# Phase 2 — separate answer guide

Attempt [the questions](phase-2.md) before reading. These are reasoning targets, not interview scripts.

1. Assigned means capacity has been committed to a specific worker, but the worker has not yet
   acknowledged it. Running means claim was accepted; actual child computation may begin later.
   Combining these states would hide dispatch-to-start delay and ownership handoff.
2. Discovery bounds declared capacity by configured limits and available OS/container information.
   Reservations are accounting promises. They do not measure usage or create per-job OS isolation.
   RSS is a current process-tree sum; the container memory limit bounds the whole container.
3. A committed assignment without reservations can overbook capacity; reservations without an
   assignment can leak capacity. One transaction makes both visible together or neither visible.
4. Consistent lock ordering reduces circular waits. `SKIP LOCKED` avoids waiting on busy candidate
   job rows, but two different jobs still compete for the same worker's capacity. Worker rows must
   serialize updates to that shared budget. Locking all workers is safe here but limits scale.
5. Spawn avoids inheriting a running parent's native-library state. A reusable process pool amortizes
   import costs and separates CPU execution from HTTP polling. Every job can still create native
   threads, so PyTorch/BLAS thread limits are also needed. Too many processes times too many threads
   can oversubscribe physical cores and reduce throughput.
6. A later claim returns the running assignment again. The same live parent recognizes active IDs;
   if it never received the first response, it submits the job once after replay. Parent loss discards
   that map. Its replacement gets a fresh identity and does not recover stranded work automatically.
7. Inference does not need derivative tracking, so disabling it saves gradient bookkeeping. Training
   computes cross-entropy, calls backward to populate gradients, and calls SGD step to update weights.
   Reducing training loss on generated labels proves an optimization path ran, not generalization.
8. Separate Docker worker containers, distinct registered UUIDs/hostnames, child PIDs, logs and
   overlapping compute intervals provide evidence. A numeric PID alone is insufficient because PID
   namespaces can reuse numbers. A local multi-container setup does not prove multi-machine scaling.
9. At most B=64 jobs are checked against W workers: O(BW) application checks per batch. There are
   additional SQL scan, locking and round-trip costs. All-worker locks serialize ticks; old infeasible
   rows can fill the window; polling costs grow with worker count; priority is not used yet.
10. Current owner/token/state predicates prevent an unrelated or changed execution from publishing
    a result through the protocol. Identical terminal reports leave results/counters unchanged;
    different payloads conflict. No token guarantees one physical execution, and Phase 2 has no
    failure-resilient delivery/recovery guarantee.

## Scenario A

A+B requires 3 CPU, so it does not fit. A+C also requires 3 CPU and too much memory. B+C requires
2 CPU but 1536 MiB, so it does not fit. Each job fits alone. None of these pairs fits regardless of
max_jobs, but max_jobs=1 would separately forbid all pairs even if resources were sufficient.

## Scenario B

The first completion releases A's resources once. A new assignment then reserves resources for B.
The repeated identical completion returns A's terminal row and does not touch counters. Releasing
again could consume B's reservation or violate the nonnegative checks. This is why idempotency
must cover the whole state change, not just keeping the same job status.

## Scenario C

The old job remains running and its old worker retains reservations. A fresh parent registers a new
UUID and can accept new work, while the old row still exists. There is no detector to clean it up.
Resetting the job to queued without checking old execution ownership can overlap computations and
let delayed completion overwrite a newer result. Phase 4 needs expiry rules, bounded attempts and
fresh fencing tokens, plus conditional publication and capacity reclamation.

## Scenario D

The query repeatedly returns only the first 64 queued jobs. None can be placed, so they remain the
first 64; the feasible CPU job is never examined. Compare bounded scanning/pagination or explicit
handling of infeasible jobs under a seeded adversarial queue. Measure fairness and dispatch work,
and keep queue/backfilling policy consistent when comparing worker-selection strategies.

## Debugging exercise

Releasing before handling a duplicate terminal request risks subtracting a second time. The repeated
report must exit without changing reservations. If the edited code changes status checks too, it may
instead reject the replay; that still violates the intended retry contract. The targeted test checks
both repeated successful responses and exact remaining CPU/memory/job counters.

## Suggested teach-back standard

A strong explanation ties each guarantee to a specific transaction, row predicate or live-process
data structure. An answer such as “the token makes it exactly once” misses the difference between
state publication and computation. An answer such as “heartbeats recover workers” describes future
work, not Phase 2. Name those limits clearly; that is evidence of understanding rather than weakness.
