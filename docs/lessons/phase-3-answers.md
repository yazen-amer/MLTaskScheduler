# Phase 3 — answer guide

Attempt [the study guide](phase-3.md) first.

1. Queue priority/order, resource checks, backfill and the transaction protocol are shared. Only
   worker selection changes. Keep workloads, worker budgets and priorities fixed when comparing.
2. It is FIFO among equal priorities, with first-fit worker selection. Equal-priority workloads give
   global FIFO candidate order among feasible jobs; backfill means it still is not strict head blocking.
3. SQL removes infeasible rows before LIMIT. A Python filter after LIMIT would still see only the
   impossible prefix. Feasible-first selection does not guarantee fairness to every feasible job.
4. The query used initial free capacity. Earlier placements consume it in the same transaction;
   a later row can stop fitting. Policy snapshots must reflect updated reservations.
5. UUIDs identify positions in a changing sorted set without relying on a stale numeric index.
   Cursor advances only for a real assignment, in its transaction. Missing nodes do not break wraparound.
6. Small work can use a small node and preserve a large one for exclusive large requests. Packing
   may concentrate CPU contention or strand an awkward resource shape. Equal CPU/memory weighting
   ignores execution duration, measured utilization and future arrivals.
7. Selection is O(W) worst case; snapshots/round-robin UUID lists need O(W) memory. A batch of B<=64
   candidates costs O(BW) application work. These bounds do not include database scan/sort/lock costs.
8. This baseline excludes database coordination, HTTP, queueing, subprocess startup and ML work.
   Better placement can save more queue time than it costs in additional scoring, or can do worse.
9. Strict priorities may starve low-priority work, and backfill may starve large jobs. An aging study
   needs common worker selection, controlled arrivals, equal capacity and a measurable fairness target.

## Scenarios

A: Yes. Available single slots can keep getting consumed before all four become free. Reserving
future capacity for an old large request or temporarily stopping backfill can help, at the cost of
leaving capacity idle. Aging priority alone does not necessarily accumulate four free slots.

B: Before commit the cursor change and assignments roll back together. After a successful commit,
both are durable even if the HTTP response is lost. A new dispatch starts after the committed UUID
and cannot assign the already assigned job again. API restarts are not cursor resets.

C: Worker-row locks serialize capacity changes; the second transaction must see the first one's
committed reservations before placing. A cursor coordinates turns, not capacity across separate
jobs. A Python thread mutex also would not coordinate independent API processes.

D: No contradiction. Decision CPU time and workload completion time measure different scopes.
Measure selection CPU cost, full dispatch transaction latency, queue wait, job runtime and batch
completion under controlled workloads with repeated trials. Do not infer throughput from a microbenchmark.

## Exercise reasoning

`test_priority_backfill_and_infeasible_window` fails for every policy after feasibility is moved
behind LIMIT: the feasible jobs are invisible. Without persistent cursor advancement, repeated
dispatch may keep starting at the first UUID; a process-local cursor could also make a same-process
test falsely reassuring. A new session verifies that the decision was committed to the database.
