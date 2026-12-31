# Phase 7: answers

Try [the questions](phase-7.md) first. These are checking points, not a speech to memorize.

1. An expanding `IN` generated more than 65,535 binds from historical workers.
   The driver rejects the statement before PostgreSQL can return zero matching jobs.
2. Both lists can grow. A typed UUID array reduces each membership list to one
   bound parameter while retaining exact membership. Payload bytes, row scans,
   lock count/duration and in-memory maps still grow; this is not a scaling solution.
3. T1 locks the initial worker snapshot. T2 registers Wnew, then dispatch assigns
   Jnew. A later broad active-job read by T1 can see Jnew without having locked
   Wnew. Exact membership in T1's captured UUID array excludes it.
4. Round-trip count is constant for a nonempty snapshot; work is not. Query plans,
   list serialization, history and active-attempt counts matter. Some passes have
   fewer queries when their snapshots are empty.
5. API loss blocks new control calls; workers only have conservative time to finish
   and publish before ownership expires. Scheduler loss stops new assignments while
   API/worker control may continue. DB loss removes the authority for claims,
   heartbeats and reports. Host loss stops the whole local deployment. None has a
   verified failover SLO today.
6. An expired computation can still perform an external effect. Fencing guards
   the database result transition. The external system needs its own idempotency
   or transactional protocol using a stable business-operation identifier.
7. "At 128 synthetic idle workers on this host, batched reads reduced recovery SQL
   calls from 130 to 3 and controlled median recovery-call time from 171.79 to
   10.54 ms." Do not transfer this ratio to job throughput.
8. A reasonable choice is safe history retention plus bounded recovery partitions,
   measured with lock-wait distributions, recovery lag and CPU/RSS under churn.
   Risks include starving a partition or pruning ownership/replay evidence too early.
   Backups/restore testing may be a better first choice if availability is the goal.
9. Both paths lock ownership before the job and revalidate state. If completion
   commits first, a later cancellation observes a terminal result. If cancellation
   makes running work cancelling first, completion follows the cancellation rules.
   The worker must not publish a successful new effect for invalid ownership.
10. A good explanation includes the problem, durable authority, separate execution,
    one failure invariant, actual evidence and a limit. It need not recite every
    endpoint or policy. See the interview answer guide for a sample outline.

Exercise: A reserves W capacity. Expiry retires W, closes A and releases its
reservation once; retry eligibility is durable. B reserves the replacement worker.
A's new report is rejected. B's accepted report releases B's reservation once.
An identical replay returns its stored receipt rather than releasing again.
Cancellation prevents retry after expiry and finalizes as cancelled; it does not
prove a paused process has physically stopped.
