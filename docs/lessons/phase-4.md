# Phase 4 study guide — Failure, ownership and recovery

Budget: **80–90 minutes**. Start with [the reliability contract](../reliability.md). You should
already be able to explain assignment/reservation transactions. Open `recovery.py`, `cluster.py`,
`execution.py`, `worker.py`, and `service.py`. Keep [answers](phase-4-answers.md) closed initially.

## 0–10 minutes: conceptual overview

A worker being silent does not prove it is dead. It might be paused or disconnected. A **heartbeat**
is a periodic report; a **lease** is permission that expires at a server-defined time. An **attempt**
is one assignment/execution of a job. Retrying creates another attempt, not another job. A **fencing
token** identifies whose result can still be accepted. It does not magically stop an old CPU process.

A retry budget prevents endless work. **Idempotency** means repeating an operation does not repeat
its state-changing effect. Submission idempotency, completion idempotency and exactly-once execution
are three different things. This project implements the first two under explicit rules, not the third.

Two invariants guide this phase:

1. Capacity is released once per attempt, in the same transaction that closes its ownership.
2. A result must still own a live lease when the API accepts it, after acquiring the relevant locks.

## 10–40 minutes: component walkthrough

### 1. Durable attempts and expiry — `models.Attempt`, `recovery.recover`

**Problem:** Phase 3 could leave a crashed worker's reservations stuck forever. Each dispatch now
increments the job attempt count and creates an assigned attempt with a fresh token and deadline.
Recovery examines worker and attempt leases under worker-before-job locks. It retires lost
incarnations, closes their active attempts, releases reservations and requeues eligible jobs together.

**Role and choice:** the database stores the ownership history needed after process restart.
Keeping only an in-memory retry counter or inferring ownership from hostname would lose essential
information. A durable message broker is an alternative transport, but it would still need a
consistent result/reservation protocol; it is not necessary for this implementation.

**Trade-offs, failure, scale:** retries may overlap old computation. Retiring an entire incarnation
is conservative and can interrupt other work on that node, but avoids reusing a suspect node's
capacity while its old children may exist. Global worker locking and scanning historical workers
limit scale. Recovery also stops while the scheduler/API/database are unavailable. A finite budget
can exhaust without successful execution; no unconditional progress promise is made.

**Inspect:** `Attempt`, `finish_attempt`, `recover`, migration `0004_recovery`, and concurrent recovery
tests. **Interview focus:** why a retry needs a fresh token, and why expiry is suspicion rather than proof.

### 2. Heartbeats and time authority — `cluster.heartbeat`, `clock.database_now`

**Problem:** delayed heartbeat/result requests must not extend expired ownership. The parent sends
increasing sequence numbers plus active tokens. The API rejects old sequences and retired/expired
workers. Only named current attempts with unexpired leases can be renewed. Database clock time is
read after the worker/job locks, because a request may wait before it can safely check ownership.

**Role and choice:** one database clock avoids trusting each worker's wall clock. PostgreSQL
`clock_timestamp()` is used rather than transaction-start `CURRENT_TIMESTAMP`. The alternative,
checking time before waiting on a lock, can accept a lease that expired during the wait.

**Trade-offs, failure, scale:** shorter leases detect failures faster but can falsely suspect slow
healthy processes. Heartbeats add writes and lock contention. Database clock jumps remain an
operational dependency. Parent acknowledgement age uses a local monotonic clock and request-start
time, with a conservative stop interval returned by the API. This helps stop stale children but
does not prove a suspended or partitioned machine stopped executing.

**Inspect:** `database_now`, `require_live`, `heartbeat`, the parent's acknowledgement guard, and
`test_completion_waiting_for_lock_uses_current_not_transaction_time`. **Interview focus:** why a
heartbeat sequence and an assignment token solve different problems.

### 3. Bounded retries and durable report receipts — `cluster.complete_job`

**Problem:** a failed or expired execution may need another chance, while repeated completion
requests must not subtract capacity twice. A retryable failure closes its attempt and stores a
backoff timestamp on the job. A successful commit also stores a canonical report hash. Repeating
that same report returns current job state without another release; changed reports conflict.

**Role and choice:** attempts separate per-execution history from the long-lived job. Backoff and
budget survive API restart. A process-local retry loop would not. Plain permanent failure is simpler
but would not recover worker loss; unlimited retries could waste resources forever.

**Trade-offs, failure, scale:** backoff increases latency and does not cure deterministic bugs.
Validation failures are not retried by default. Assignment consumes budget even before compute starts.
Report receipts and history grow the database. A delayed expired result is rejected even if its
calculation was correct. Publication ownership, not mathematical correctness, decides acceptance.

**Inspect:** `finish_attempt`, retry eligibility in dispatch, report hashing in `complete_job`, and
`test_retry_budget_and_backoff`. **Interview focus:** why an old accepted failure receipt can remain
harmless even after a later attempt has reserved resources.

### 4. Cancellation and independent process cleanup — `request_cancel`, `JobProcess`

**Problem:** writing cancelled in a row cannot stop a running process. Queued/assigned work can be
cancelled immediately under locks. Running work becomes cancelling and retains reservations. The
worker stops and joins that particular child, then reports cancelled. Worker loss falls back to
lease expiry, which finalizes cancellation and retires the incarnation without retrying the job.

**Role and choice:** each attempt has a separately terminable spawned process. The earlier reusable
pool could not safely kill one task independently. A dedicated per-attempt temporary directory
holds an atomically renamed JSON report; killing one child cannot corrupt a shared sibling queue.
The parent only treats the report as publishable after the child exits.

**Trade-offs, failure, scale:** repeated interpreter/torch startup costs more than a warm pool.
That is a deliberate correctness trade-off for Phase 5 to measure. OS termination can fail; the
worker must not acknowledge cancellation while its child remains alive. Killing a parent or a
machine can leave physical computation outside immediate control, but stale database reports remain
fenced. Built-in jobs have no external side effects or untracked process descendants.

**Inspect:** `request_cancel` owner discovery/revalidation, `JobProcess.stop/cancel/collect/close`,
`execute_to_file`, and the cancel-versus-success race test. **Interview focus:** why cancelling keeps
capacity reserved and why a different lock order could deadlock.

### 5. Submission idempotency — `service.submit_job`, API header

**Problem:** the database may commit a submission while its HTTP response is lost. The client can
retry using the same key. Canonical validated input, including defaults, produces a request hash.
A unique database key resolves concurrent duplicates. Same key/different payload returns conflict.

**Role and choice:** the key and job commit together; there is no separate cache to lose or expire
inconsistently. A Python check-then-insert alone races. The uniqueness exception path reloads the
original job instead of treating a genuine duplicate as a new request.

**Trade-offs, failure, scale:** callers without a key still create distinct jobs. Keys are currently
global to the local unauthenticated API and retained with jobs; production needs tenant scoping and
a retention policy. A successful replay response does not prove the client caused a new insertion.
It certainly does not guarantee the ML computation ran exactly once.

**Inspect:** `submit_job`, `Idempotency-Key` validation, unique migration constraint, and concurrent
idempotency test. **Interview focus:** what happens when twenty clients race with the same key.

## 40–55 minutes: trace a failure and a cancellation

Draw one job and two workers. Follow the real attempt history endpoint:

1. A job commits queued with budget three and count zero.
2. Dispatch reserves worker A and creates attempt 1/token X. Claim makes it running.
3. A pauses: no heartbeat is received. Lease expiry alone cannot prove physical death.
4. Recovery locks A/job, retires A, closes X as expired, releases A's reservation and requeues.
5. After backoff, dispatch reserves B and creates attempt 2/token Y. B executes and commits success.
6. A resumes and sends X. The API returns 409; B's result and reservations are not touched.

Now trace another running job through cancellation: running -> cancelling -> child termination/join
-> cancelled/release. Point to where the reservation is retained. If success wins the transaction
race first, cancellation instead receives 409. If cancellation intent wins, success receives 409.

Read the recorded fault evidence rather than relying on this ideal trace. The fault script pauses
and kills actual worker containers running real ML work. Its observed intervals are functional
evidence, not a statistically controlled recovery-time benchmark.

```powershell
uv run pytest -q -p no:cacheprovider --basetemp=.test-tmp-study -k 'recovery or idempotency or cancellation'
# Requires the test database variable for PostgreSQL-specific races:
docker compose --profile test run --build --rm test
```

Only run `scripts/faults.py` when the local lab has no unrelated workloads: it deliberately restarts,
pauses and kills the project's worker containers. Read its safety checks before doing so.

## 55–72 minutes: questions and scenarios

1. How are job identity, worker incarnation, attempt number and token different?
2. Why does lease expiry not establish that old computation stopped?
3. Why read actual database time after acquiring locks instead of transaction-start time?
4. What does an increasing heartbeat sequence prevent that an attempt token does not?
5. Why retire the whole incarnation instead of immediately returning its slots to its free pool?
6. Which failures retry, how is backoff calculated, and what consumes the budget?
7. Why keep a durable receipt for completion as well as an idempotency key for submission?
8. Why did this phase replace a reusable process pool with dedicated children?
9. What does a cancelled API state prove after worker acknowledgement versus lease expiry?
10. State the project's actual execution guarantees without claiming exactly-once behavior.

**Scenario A:** success commits, then the response disappears. The parent sends the same completion
again. Explain every counter/version effect. What changes if the payload has a different checksum?

**Scenario B:** the worker remains alive but one attempt's lease expires. The next heartbeat lists
the token with a very large fresh sequence number. Can it revive the attempt? What should recovery do?

**Scenario C:** a completion starts its transaction before expiry but waits on a worker-row lock
until after expiry. Should it be accepted? How does the PostgreSQL test demonstrate the distinction?

**Scenario D:** cancellation intent commits, then the parent crashes before stopping its child.
Where is capacity held, how is it eventually reclaimed, and can you promise external side effects stopped?

## 72–82 minutes: short debugging exercise

Predict the consequences of moving the durable-report-receipt check below reservation release.
Use the retry test where attempt 1's failure is replayed while attempt 2 holds capacity. Which
reservation could be incorrectly released? Optionally make that small change locally, run
`-k retry_budget`, then restore it. Do not edit or delete the live database to do the exercise.

Second prediction: replace `clock_timestamp()` with `CURRENT_TIMESTAMP`. Explain why a test with
no row-lock wait might still pass while the lock-wait expiry test catches the defect.

## 82–90 minutes: teach back and checklist

- [ ] I can trace durable submission through retry attempts to a terminal result.
- [ ] I can separate time authority, heartbeat ordering and execution ownership.
- [ ] I can explain the order worker -> job -> ownership/time validation -> atomic state change.
- [ ] I can explain why recovery retires an incarnation and never revives an expired lease.
- [ ] I can show how a replay avoids another resource release, including across attempts.
- [ ] I can explain cancelling as intent and identify both ways it becomes cancelled.
- [ ] I can explain the child-process change and its startup-cost trade-off.
- [ ] I can describe idempotency-key concurrency and its local/global scope limit.
- [ ] I can name assumptions and avoid promising exactly-once execution or unconditional success.

Explain in your own words why a correct but expired result must be rejected, and why cancellation
needs both a database transition and process handling. Share your answer for feedback before
explicitly approving Phase 5.
