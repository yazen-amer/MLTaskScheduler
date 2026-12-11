# Phase 3 study guide — Placement policies and honest comparisons

Budget **80–90 minutes**. Have `policies.py`, `cluster.dispatch`, migration 0003 and
[the scheduling contract](../scheduling.md) open. Keep [the answers](phase-3-answers.md) closed
until you attempt the questions. You should already understand assignments and resource reservations.

## 0–10 minutes: conceptual overview

Scheduling answers two different questions: **which job should we consider next**, and **where
should it run**? Queue ordering answers the first. Worker selection answers the second. If a
comparison changes both simultaneously, you cannot tell which change caused a result.

A **feasible** placement fits all declared resources and a job slot. **First-fit** picks the first
feasible worker. **Round-robin** rotates a cursor through the workers. **Best-fit** selects the
tightest remaining space according to a score. **Backfilling** lets a job that fits pass one that
currently does not. **Starvation** means some work keeps waiting while other jobs make progress.
These terms describe different choices; none implies failure recovery or globally optimal scheduling.

This implementation compares three worker policies under one common priority/FIFO queue contract.
The default policy remains FIFO; mixed-priority queues are FIFO within priority classes. An assigned
low-priority job is not interrupted by a later high-priority job.

## 10–40 minutes: four components to inspect

### Pure placement rules — `policies.py`

**Problem:** policy code mixed with SQL would be hard to compare and reason about. `Request` and
`Capacity` expose only the requirements and resources needed for a decision. `Capacity.fits` checks
all admission budgets; `choose_worker` selects a feasible snapshot or returns None. It never commits
or changes job state. The transaction layer remains responsible for making the choice real.

**Choice and alternatives:** explicit immutable snapshots keep tests deterministic and avoid passing
live database sessions into algorithms. A class hierarchy with one subclass per policy was considered
unnecessary for three small rules. A strategy enum plus one well-scoped function is enough.

**Trade-offs, failure and scale:** first-fit is cheap but UUID order says nothing about workload
cost. Round-robin spreads turns, not utilization. Best-fit performs more scoring and can create other
fragmentation; it does not know execution duration. All policies are O(W) worst case, with different
constants. Invalid advertised capacities would corrupt scores, so schema/DB checks enforce positive
denominators. Correct selection alone cannot prevent races after the snapshot was taken.

**Inspect:** `Capacity.fits`, `choose_worker`, its `residual` score, and the heterogeneous-node test.
**Interviewer focus:** why immutable snapshots; what resource-aware really means in this project.

### Shared priority queue and feasibility — `cluster.dispatch`

**Problem:** Phase 2 considered only the oldest 64 rows. Sixty-four impossible jobs could hide
every feasible job behind them. Phase 3 locks accepting workers, builds SQL feasibility conditions
from their remaining resources, filters before LIMIT, then orders feasible jobs by priority/time/UUID.
After each placement it rebuilds snapshots from updated reservations and rechecks fit.

**Choice and alternatives:** using the same queue contract across policies isolates worker selection.
Filtering before batching closes the specific starvation bug without scanning an unbounded Python
list each tick. Paginating every queued row, rejecting impossible jobs permanently, or adding aging
were alternatives; each introduces different cost or fairness semantics. A large request might
become feasible after capacity changes, so it stays queued rather than being silently failed.

**Trade-offs, failure and scale:** priorities can starve lower classes. Backfill can starve large
requests. This change does not claim general starvation freedom. The SQL OR grows with worker count;
the database still scans/sorts/locks candidate rows. Dispatch locks workers, then jobs, and commits
assignments with reservations. A new policy never justifies removing that locking invariant.

**Inspect:** the `fits` SQL expressions, `.where(...)` before `.limit(64)`, priority ordering,
`Capacity.from_worker` inside the loop, and `test_priority_backfill_and_infeasible_window`.
**Interviewer focus:** why LIMIT before filtering differs from filtering before LIMIT.

### Round-robin persistence — `SchedulerState` and migration 0003

**Problem:** an in-memory cursor resets on API restart and can diverge between processes. A singleton
database row stores the last selected UUID. Round-robin locks it before workers and advances it in
the assignment transaction. Replayed dispatch ticks operate on the next committed position.

**Choice and alternatives:** a single durable row is easy to inspect and sufficient while dispatch
is centralized. Redis or process-local cursor coordination would introduce another state owner.
Storing a numeric list index would be fragile when workers join or disappear; storing a UUID lets
binary search find the next position in the current sorted list.

**Trade-offs, failure and scale:** the cursor is a serialization point, although worker locks already
serialize placement. If the assignment transaction rolls back, so does cursor movement. Switching
policies does not reset it. Missing/drained nodes are skipped by using the current worker list.
This state does not detect dead workers or reclaim reservations; that is Phase 4.

**Inspect:** `models.SchedulerState`, `0003_scheduling.upgrade`, cursor locking/update in dispatch,
`bisect_right`, and `test_round_robin_cursor_survives_new_database_session`.
**Interviewer focus:** why state durability and lock ordering both matter.

### Baseline measurement — `benchmarks/placement.py`

**Problem:** apparent algorithm improvements can be invented accidentally through unfair workloads
or measuring different scopes. This script fixes seeds and snapshots, warms up, rotates policy order,
and retains every trial. It records median/p95 selection-call time for each worker count and policy.

**Choice and alternatives:** a pure-decision baseline is a small, reproducible Phase 3 measurement.
It intentionally does not pretend to measure the distributed system. A full event simulator could
explore workloads but would introduce modeled timing assumptions. Real end-to-end benchmarking
needs controlled arrival rates, trials, hardware and warmup; that larger experiment is Phase 5.

**Trade-offs, failure and scale:** first-fit often exits early in these snapshots while best-fit scans
all candidates. That explains a CPU cost difference, not system throughput. Nanosecond timings are
sensitive to interpreter/OS load and include timer overhead. SQL, snapshot conversion, HTTP, queue
wait and ML execution are outside this measurement. More worker nodes increase the selection work,
but this baseline does not establish a cluster scaling limit.

**Inspect:** warmup, strategy-order rotation, fixed `random.Random`, records in the JSON file and
the summary table in `docs/verification/phase-3.md`. **Interviewer focus:** what the results can support
and what would be required before writing a resume speedup claim.

## 40–55 minutes: an execution trace

Draw two nodes: A=4 CPU/2048 MiB, B=1 CPU/512 MiB. Give A the smaller UUID. Submit S=1 CPU/512 MiB
followed by L=4 CPU/2048 MiB at equal priority.

1. SQL sees both requests feasible against the initial worker budget and returns S before L.
2. FIFO selects A for S. A now has only 3 CPU/1536 MiB free; B cannot hold L. L stays queued.
3. With an empty equivalent starting state, best-fit scores A as 1.5 remaining normalized units
   and B as 0. It selects B for S, then places L on A. Two jobs can be assigned in this example.
4. Round-robin with no prior cursor starts on A. Its next turn rotates to B, but L does not fit
   either node now. Cursor state is committed with S's assignment, not advanced by a failed choice.
5. Completion eventually releases S's reservation, allowing future placement. No job is retried
   merely because a selection returned None.

Now add a priority-100 job that requires 64 CPU ahead of these jobs. Show why it remains queued
without hiding the smaller feasible work. Explain why it would still need a capacity change to run.

Try the pure tests and inspect the active cluster policy:

```powershell
uv run pytest -q --basetemp=.test-tmp-study -k 'best_fit or priority_backfill or cursor'
Invoke-RestMethod http://127.0.0.1:8000/v1/scheduling
uv run python benchmarks/placement.py
```

Use the README to start the execution profile if you want to run real jobs; it was stopped after
verification. Resetting a test fixture is different from deleting the persistent local database.

## 55–72 minutes: interview and scenario questions

1. What is shared across these algorithms, and what variable changes in the comparison?
2. In what sense is this policy FIFO under mixed priorities? When is it a global FIFO baseline?
3. Why can an impossible high-priority job no longer hide the 65th feasible request?
4. Why recheck resources after querying feasible candidates?
5. Why does round-robin store a UUID instead of a list index, and when does its cursor advance?
6. Why might best-fit preserve a large node? Give a case where tight packing is undesirable.
7. What are the worst-case time and memory costs per decision and per batch?
8. Why does measured selection-call time not determine end-to-end throughput?
9. What fairness problems still exist, and what would an aging experiment need to hold constant?

**Scenario A:** a job has high priority but needs all four CPU slots. A stream of one-CPU jobs keeps
filling individual free slots. Can feasible-first backfill starve it? Propose one mitigation and its cost.

**Scenario B:** an API crashes after choosing the next round-robin node but before COMMIT. Which
cursor position should the replacement read? What if the commit succeeds but the HTTP response is lost?

**Scenario C:** two concurrent dispatches each see an empty worker. One policy chooses it for job X;
the other chooses it for job Y. What prevents overbooking? Would sharing only a thread-safe cursor help?

**Scenario D:** pure best-fit takes more CPU time than FIFO, yet on one heterogeneous workload it
finishes the batch earlier. Is that contradictory? Which measurements would separate these effects?

## 72–82 minutes: debugging exercise

Predict first: move the SQL feasibility filter from the WHERE clause to a Python-only check after
the first 64 queued rows are fetched. Which regression test should fail, and why?

Optionally make that small edit, run `-k priority_backfill`, and restore it. Or trace 70 impossible
requests followed by one feasible job on paper. Do not change production queue state to do this exercise.

Second prediction: omit the cursor update from the assignment transaction. Would a single-process
two-call test pass if the worker list changed? Why is a new-session persistence test more convincing?

## 82–90 minutes: teach back and checklist

- [ ] I can separate queue ordering, resource feasibility, worker selection and transaction commit.
- [ ] I can explain FIFO within a priority class without calling it strict global FIFO.
- [ ] I can compute the best-fit score for two concrete workers.
- [ ] I can explain cursor persistence, rollback, and removed-node behavior.
- [ ] I can trace why more than 64 infeasible jobs no longer hide feasible work.
- [ ] I can name both remaining starvation cases without promising fairness guarantees.
- [ ] I can explain why all policies still require worker-row locks.
- [ ] I can state the exact scope and limitations of the initial timing baseline.
- [ ] I can distinguish verified functional behavior from unmeasured throughput improvements.

In your own words: explain one input where best-fit helps, one where it might hurt, and why a faster
selection function might still produce a slower batch. Share the explanation for feedback before
explicitly approving Phase 4.
