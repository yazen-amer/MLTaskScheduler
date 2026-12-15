# Phase 4 — separate answer guide

Try [the questions](phase-4.md) before reading.

1. Job ID identifies a durable request; worker UUID identifies one parent lifetime; attempt number
   counts assignments for that job; a fresh token identifies the current ownership claim.
2. Silence can be a pause or partition. An old child may continue computing or resume later. Leases
   revoke publication rights; they do not remotely stop a CPU or roll back external side effects.
3. A lock wait can outlast the lease. Transaction-start time would incorrectly describe a still-valid
   lease. Actual database time after the locks validates ownership at the point it can be acted on.
4. Sequence numbers reject older heartbeat updates within one incarnation. Attempt tokens distinguish
   executions, especially after reassignment. Neither alone replaces the lease-time check.
5. A suspect incarnation may still run old work. Reusing its apparent free slots could overbook its
   physical resources. Retirement excludes it; a replacement gets a new identity. Physical overlap
   across old/new workers can still occur, so exactly-once computation is not guaranteed.
6. Expired ownership and explicitly retryable failures retry while budget remains. Backoff doubles
   from the configured base and caps at 30 seconds. Every assignment consumes one attempt, even
   before computation. Ordinary deterministic errors fail immediately; budgets bound repeated failure.
7. Submission keys prevent duplicate jobs after a lost submission response. Completion receipts
   prevent repeated accepted reports from changing results or releasing capacity twice. A receipt
   persists even when a later attempt runs; it is not an execution deduplication oracle.
8. A process pool amortizes imports but cannot safely terminate only one running task. Dedicated
   children make cancellation and lost-ownership cleanup explicit; they repeat startup/import costs.
9. A cooperating worker acknowledges only after stopping/joining its child. Expiry-based finalization
   instead proves the server revoked ownership and retired the incarnation, not physical termination
   on an unresponsive machine. Built-ins avoid external side effects to keep this boundary tractable.
10. Durable acceptance, bounded retries, current-live-owner publication, and replay-safe state changes.
    Duplicate/overlapping computation remains possible; feasible resources and working infrastructure
    are required for progress. Exhaustion can fail without a successful execution. No exactly-once claim.

## Scenarios

A: The identical report matches its durable receipt and returns current state without a new version
or counter change. A different checksum changes the hash and conflicts. A receipt represents the
accepted report; it does not authorize a later different result from the same token.

B: No. A higher sequence cannot renew an already expired attempt. Recovery retires that incarnation
and reclaims all its active ownership. This also addresses a control loop that claims liveness while
one execution has stopped renewing its permission.

C: Reject it. The test begins a transaction, holds a conflicting row lock long enough for the lease
to expire, then releases it. `clock_timestamp()` sees the elapsed real time after the wait, while a
transaction-start timestamp could incorrectly accept the report.

D: The cancelling job retains capacity until acknowledgement or recovery. Expiry closes it as
cancelled, releases counters once and retires the old incarnation; it does not retry cancelled work.
The server cannot promise external side effects stopped. Its stale report must not become a success.

## Exercises

Releasing before checking the receipt can subtract capacity belonging to attempt 2 when an accepted
failure report from attempt 1 is replayed. Depending on other work, this either silently undercounts
reservations or violates nonnegative checks. Receipt handling must precede any state-changing effect.

Replacing the clock expression often passes simple fast tests because little time elapses between
transaction start and validation. The deliberately held row lock creates the critical expiry window.
Tests should exercise the failure boundary rather than repeat the implementation's happy path.
