# Phase 7: defending the design

Read [the audit](../audit.md), `recovery.py`, `cluster.py` and
`tests/test_recovery_batching.py`. Attempt these questions before
[the separate answers](phase-7-answers.md). The accompanying
[interview guide](interview-guide.md) revisits all seven phases.

## The point of this phase

An interview is less about listing features than explaining one concrete decision
and its failure boundary. Start with a request. Describe the transaction and owner.
Name a failure. Explain what becomes durable, what can run twice, and what evidence
would convince you. You should be able to trace this without memorizing a script.

The audit found a useful example: an optimization reduced round trips but retained
one bind per historical worker. At 66,000 retired workers the driver rejected the
query before any recovery occurred. A constant number of queries is not constant
cost. List size, returned rows, lock duration and memory still grow.

## Read the fix closely

`snapshot_membership` selects the dialect-specific expression. PostgreSQL adapts
a list of UUID values into one typed array; `ANY` compares the column with its
elements. Empty-worker cases still skip the query. SQLite keeps its existing small
test path. The attempt lookup uses the same expression so a second large list
does not retain the original failure mode.

Why preserve a list from the locked workers instead of a broad join? The first
query fixes the set whose ownership rows this transaction locked. Another worker
can register later. Reading its active jobs without its ownership lock would
violate the review's premise. Reducing parameter count must preserve concurrency
semantics, not merely return the same results in an idle unit test.

The new regression is deliberately above the server's parameter limit. It verifies
the original failure trigger. It does not benchmark production recovery throughput
or prove fairness, bounded retention, or behavior with 66,000 executing workers.

## Questions and teach-back

1. Explain the old failure using the number of query parameters. Why was an empty
   active-job table still enough to fail?
2. Why change both worker-ID and attempt-token lookups? What does `ANY` improve,
   and which costs remain proportional to history?
3. Give an interleaving that makes an unlocked broad active-job query unsafe.
4. A teammate says "three SQL queries means O(1) recovery." Correct the claim.
5. Sketch what happens when the API dies, the scheduler dies, the database dies,
   and the physical host dies. Which existing work can continue in each case?
6. Explain why stale-result fencing does not make a credit-card charge exactly once.
7. Explain the Phase 5 timing result in one sentence without overstating it.
8. Which next scaling change would you make first, and what would you measure
   before and after it? Give one risk introduced by that change.
9. Walk through a valid completion racing with cancellation. Name the locks and
   why the transaction order, rather than wall-clock arrival, decides the outcome.
10. Deliver a 90-second project explanation, then a five-minute deep dive on one
    difficult issue. Include one limitation you actually understand.

## Short exercise

On paper, track worker W, job J, tokens A and B and the reserved CPU count:
assignment A; W pauses; A expires; J requeues; another worker receives B; W reports
A; B finishes. Add a lost HTTP response after B's commit and its identical replay.
At each step write the authoritative state and distinguish it from computation
that might still exist. Explain how your answer changes if J was cancelling.

## How to study

Use a first session for the bug and source trace, then a second for the mock.
Time is flexible. Stop reading once you can explain the chain from memory and
answer follow-ups; reread a small source section when you cannot. Implementation
and written preparation are complete independently of your learning assessment.
The live mock remains pending until you answer questions and receive feedback.
