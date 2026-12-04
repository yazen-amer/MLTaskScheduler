# Phase 2 study guide — Independent workers and real ML execution

Plan for **80–90 minutes**. Prerequisite: trace a Phase 1 submission through COMMIT. This guide
uses the actual implementation. Keep [execution contracts](../execution.md) beside the code and
leave [the answer guide](phase-2-answers.md) closed until you have attempted the questions.

## 0–10 minutes: the mental model

A durable job is a request. An **assignment** connects that request to one worker and reserves
capacity. A worker **parent** coordinates HTTP requests and child processes; an execution **child**
does tensor computation. These are separate operating-system processes. Two worker containers
have independent parents and address spaces, even though the local Docker laboratory shares
one physical host.

A **reservation** promises capacity to a job. It is neither measured usage nor an OS limit.
An **assignment token** identifies which execution is allowed to report a result. A **replay-safe
operation** can receive the same request again without repeating its state-changing effect.
A **row lock** asks the database to make conflicting writers wait until the transaction ends.
**Backpressure** limits accepted work rather than starting unlimited execution; here resource
and concurrency reservations bound what each worker can be assigned.

The path is now:

```text
submit -> queued -> scheduler tick -> assigned + capacity reserved
       -> worker claim -> running -> spawned child -> completion report
       -> succeeded/failed + capacity released
```

Polling adds delay but avoids a second queue that must agree with the database. There is still no
crash recovery: periodic resource reporting does not automatically make a system fault tolerant.

## 10–40 minutes: guided code walkthrough

Spend roughly six minutes on each component. For each, explain its purpose before reading the code.

### 1. Worker discovery and registration

**Problem and mechanism:** independent workers need to advertise the work they can accept.
`worker.discover_cpu` considers CPU affinity and Linux cgroup v2 quota. `discover_memory_mb`
considers the process/container memory ceiling, leaves overhead headroom, and applies configuration
ceilings. `worker.main` registers a generated UUID, hostname, CPU slots, MiB and concurrency limit.
The `Worker` row separates declared capacity, reserved capacity and reported process-tree RSS.

**Architectural role and choice:** the parent owns one identity for its lifetime. Retrying its
registration reuses that identity; a restart gets a new UUID. `cluster.register_worker` returns
the original row for an identical request and rejects changed capacity for that identity.
An alternative is a stable hostname ID, but hostname reuse can make a new process accidentally
inherit a dead process's work. A durable incarnation/lease design belongs to Phase 4.

**Trade-offs, failure and scale:** fresh IDs simplify ownership but leave old rows after restarts.
The database does not expire them. A 25% memory margin is a conservative declaration, not proof
that all workloads fit. RSS summation can double-count shared pages. Adding workers increases
poll traffic and registry size; the current dispatch scan includes old rows, so unbounded churn
needs cleanup later.

**Inspect:** `worker.discover_cpu`, `worker.discover_memory_mb`, `worker.main` registration block,
`models.Worker`, `cluster.register_worker`, and migration `0002_workers.upgrade`.
**Likely interviewer prompt:** “Why is `os.cpu_count()` insufficient inside a container?”

### 2. Scheduler and atomic reservations

**Problem and mechanism:** two dispatch requests can see apparently available capacity and
overbook a worker. `scheduler.main` requests a dispatch tick; `cluster.dispatch` locks workers
in UUID order, locks up to 64 oldest queued jobs, checks three resource limits, then commits
the assignment and counter increments together. GPU jobs are infeasible because workers are CPU-only.

**Architectural role and choice:** the scheduler process controls when placement happens; the API
owns transactional coordination. Separate workers cannot race an in-memory capacity dictionary
because PostgreSQL is the authority. An alternative is to put transactions directly in the scheduler,
but then scheduler replicas need database credentials and another state-changing interface.
A message broker is possible but adds a queue/database consistency boundary.

**Trade-offs, failure and scale:** worker-row locking serializes dispatch; it trades throughput for
straightforward safety. All multi-row operations lock workers before jobs to reduce deadlock risk.
`SKIP LOCKED` avoids waiting on busy job rows; it does not protect worker capacity by itself.
Batch work takes at most 64 times W feasibility checks for W workers, plus database costs. Old
infeasible jobs can occupy the whole batch window. Priority and the three-policy comparison are
not implemented yet. A dead worker can keep its reservations indefinitely.

**Inspect:** `scheduler.main`, `cluster.dispatch`, worker reservation checks in `models.py`, and
`test_concurrent_dispatch_and_completion_conserve_capacity`.
**Likely interviewer prompt:** “If job rows are locked, why lock worker rows too?”

### 3. Claim protocol and parent/child concurrency

**Problem and mechanism:** a worker needs to find assignments without blocking its control loop
for the duration of training. `claim_assignments` changes assigned to running and returns active
payloads plus tokens. The parent submits unseen IDs to `ProcessPoolExecutor`, explicitly using
the `spawn` multiprocessing context. Its `active` dictionary tracks futures and pending reports.

**Architectural role and choice:** child processes import torch and compute; the parent continues
claim/report requests. Spawn starts a fresh interpreter instead of copying a parent's live runtime
with fork. Threads would share process state and torch RNG settings; a thread pool also offers less
isolation from a native-library crash. Launching one fresh process per job would be simpler but
repeat import costs every time. A reusable process pool amortizes those costs.

**Trade-offs, failure and scale:** each child consumes interpreter/framework memory. Concurrency
is bounded by maximum jobs, CPU and memory reservations. `torch.set_num_threads(job.cpu)` matters:
two jobs using one slot each should not each start a full-host thread team. The active map survives
lost HTTP responses while the parent lives, not crashes. A pool crash can stop the parent; no lease
reclaims its work yet. More children do not create more physical CPU cores.

**Inspect:** `cluster.claim_assignments`, `worker.main` pool/active-map loop, `client.ClusterClient.post`,
and `test_real_inference_is_seeded_and_runs_in_spawned_child`.
**Likely interviewer prompt:** “How do you know this project uses real independent processes?”

### 4. Real inference and lightweight training

**Problem and mechanism:** sleep calls cannot validate ML execution. `workloads.execute` revalidates
the payload, fixes the RNG seed, sets CPU thread count, and constructs a `128 -> 64 -> 8` MLP.
Inference performs real forward passes with autograd disabled. Training creates reproducible
teacher-generated labels and performs SGD: clear gradients, forward, loss, backward, step.

**Architectural role and choice:** these bounded built-ins give predictable local computation with
no downloads or arbitrary code execution. Alternatives are a pretrained network or external dataset;
both increase storage, network and setup variation. Generated data enables meaningful scheduler
experiments, but a lower training loss is not a claim about model generalization.

**Trade-offs, failure and scale:** tensor allocation and thread settings affect cost; declared MiB
does not enforce a per-job memory ceiling. The container has a total limit. A normal Python exception
becomes a failed completion; OOM or a native crash is more disruptive. Results persist checksums,
losses and execution metadata, not model weights. Repeated inference initializes its model once
per job, and import/startup time is excluded from its reported compute interval. Mixed job lengths
will matter in the Phase 3 scheduling comparison.

**Inspect:** `workloads.execute`, `schemas.ExecutionResult`, the worker extra/index in `pyproject.toml`,
and `tests/test_workloads.py`. Compare `initial_loss` and `final_loss` from a real training job.
**Likely interviewer prompt:** “What does this training result prove, and what does it not prove?”

### 5. Completion, replay safety and graceful shutdown

**Problem and mechanism:** the API may commit a result and lose its response. `complete_job` locks
worker then job, validates worker ID/token/running state, and commits terminal status plus reservation
release. An identical terminal request returns existing state. Different tokens, owners, or terminal
payloads conflict. The parent caches one report body until it gets acknowledgement; it does not
recompute duration or results on every retry.

**Architectural role and choice:** result publication and capacity release belong in one database
transaction. An alternative is separate release/result requests, but a crash between them leaks or
double-releases capacity. On termination, the parent first drains the worker registration, then
finishes existing assignments while the API remains available. A forced stop is simpler operationally
but leaves the queue needing recovery that Phase 2 does not provide.

**Trade-offs, failure and scale:** row contention increases for busy workers. Replay safety survives
a lost response but not loss of the parent's active map or a broken machine. Tokens protect accepted
completion writes, not the number of times a computation might execute under a future retry design.
Reports arriving every second merely update a timestamp and RSS; no detector interprets that
timestamp yet. A 90-second Compose grace period is finite and assumes a reachable control plane.

**Inspect:** `cluster.complete_job`, `cluster.drain_worker`, cached completion handling in `worker.main`,
`schemas.Completion.consistent_outcome`, and the repeated-completion PostgreSQL test.
**Likely interviewer prompt:** “Why can you claim idempotent completion but not exactly-once execution?”

## 40–55 minutes: run and narrate the system

```powershell
docker compose --profile execution up --build -d --scale worker=2 --wait
python scripts/e2e.py
Invoke-RestMethod http://127.0.0.1:8000/v1/workers
docker compose logs --tail 30 scheduler worker
```

The E2E script submits eight real workloads and records raw results under `.test-tmp-e2e/`.
It requires successful inference/training, two distinct worker IDs, overlapping actual computation
intervals across workers, and overlapping distinct child processes inside a worker. It also checks
training loss reduction and released capacity. Different containers may have the same numeric PID;
compare `(hostname, pid)`, not PID alone.

Trace one 1-CPU/512-MiB job on a worker with capacity 2 CPU/1024 MiB and max_jobs=2:

| Step | Job state/version | Reserved CPU/MiB/jobs |
|---|---|---|
| Commit submission | queued / 1 | 0 / 0 / 0 |
| Dispatch commit | assigned / 2 | 1 / 512 / 1 |
| Claim commit | running / 3 | 1 / 512 / 1 |
| Successful completion | succeeded / 4 | 0 / 0 / 0 |
| Identical completion replay | succeeded / 4 | 0 / 0 / 0 |

A second job changes the counters concurrently, so the table assumes no other work. Explain why
the version changes on job transitions but a worker's RSS report does not change a job version.

The API claim timestamp precedes process startup/import. Locate actual child compute timestamps
in the JSON and explain why API `started_at` is insufficient to prove simultaneous model execution.

## 55–70 minutes: interview and scenario questions

Answer these before opening the separate guide:

1. Why introduce assigned as a separate state from queued and running?
2. What does resource discovery measure, and what does each reservation actually promise?
3. Why commit an assignment and its reservations together?
4. How do worker-before-job locks help? What does `SKIP LOCKED` fail to solve?
5. Why use spawn and a process pool? Why bound PyTorch's thread count too?
6. What happens if a claim response is lost? What if the whole worker parent dies?
7. Why does inference disable autograd? What changes model parameters during training?
8. Which evidence distinguishes two real workers from a single process pretending to be a cluster?
9. What are the current dispatch complexity and scaling limits?
10. What precisely is guaranteed by the completion token and duplicate-result handling?

**Scenario A:** worker capacity is 2 CPU and 1024 MiB. Job A requests 2 CPU/512 MiB; B requests
1 CPU/512 MiB; C requests 1 CPU/1024 MiB. Which pairs fit? How does max_jobs change the answer?

**Scenario B:** completion commits, freeing 512 MiB. The HTTP response is lost; a new job is assigned
before the worker repeats its completion report. What must happen to the reserved counters on replay?

**Scenario C:** kill a worker parent after its claim commits. Its child may or may not have finished.
The parent restarts under a new UUID. Predict job states and capacity accounting. Why is simply
declaring the old job queued an insufficient future recovery protocol?

**Scenario D:** the first 64 jobs request GPU capacity, and the 65th is a feasible CPU job. Why might
the CPU job wait forever under the current bounded dispatch query? Propose a Phase 3 experiment
without claiming this phase already solves it.

## 70–82 minutes: short debugging exercise

Predict first: in `cluster.complete_job`, move the duplicate-terminal-state branch below the
reservation subtraction. What happens after a lost response and repeated completion?

Optionally make that small edit locally, run the targeted completion test and restore the original
code immediately afterward. Keep the API/worker containers on the committed version while studying.

```powershell
uv run pytest -q --basetemp=.test-tmp-study -k dispatch_claim_and_idempotent_completion
```

For a no-edit version, take Scenario B and calculate counters after every transaction on paper.
Then find the exact branch in the code that keeps the replay from releasing another job's resources.

## 82–90 minutes: teach back and checklist

- [ ] I can draw API, PostgreSQL, scheduler parent, worker parents, and execution children.
- [ ] I can trace queued/assigned/running/terminal transitions and reservation ownership.
- [ ] I can distinguish declared resources, reservations, RSS and container limits.
- [ ] I can explain why one locked job row does not protect a worker's remaining capacity.
- [ ] I can describe spawn, the active map and a cached pending completion body.
- [ ] I can explain inference versus training using the actual torch calls.
- [ ] I can interpret hostname/PID and compute timestamps as evidence with clear local-host limits.
- [ ] I can explain a replay without double-release and name the exact protecting branch.
- [ ] I can identify what gets stranded by a crash today and avoid an exactly-once claim.
- [ ] I can name the batch-window starvation and worker-table locking limitations.

Explain these in your own words before advancing: why assignment and reservation share a transaction;
why a live parent's response retry differs from crash recovery; and why increasing concurrency can
make throughput worse. Share your answers for feedback. Phase 3 requires explicit approval.
