# Interactive scheduler mock interview

Status: prepared, not yet conducted. No learner score or completed assessment is
claimed. We can do this in chat after the implementation/PDF delivery.

Allow roughly 35-50 minutes when convenient. Answer one question at a time without
reading the answer guide. The interviewer should choose a follow-up from the
complete guide, ask for an example, then give feedback after the answer.

1. In 90 seconds, explain the problem, components, hardest issue and current limit.
2. Trace one job and its resource reservation from submission to successful report.
3. A worker pauses for a minute and later submits a result. Walk through two
   possible lease outcomes and distinguish DB authority from ongoing computation.
4. A completion commits but the response is lost. The worker retries after the job
   has moved on. What prevents a second release or a conflicting new effect?
5. Compare the three policies on a small heterogeneous two-worker example. Name
   a starvation case and a possible mitigation with a tradeoff.
6. A user cancels while a child finishes. Explain the race and the acknowledgement.
7. Defend the recovery benchmark result and identify a claim it cannot support.
8. Explain the 66,000-worker-history bug and a safe next scaling change.
9. The DB fails during heartbeat traffic. Explain current behavior and an actual
   failover/restore plan you would test before claiming availability.
10. Pick a decision you would change for a different workload. Explain why.

## Scoring and feedback

For each answer use 0-3: 0 missing/incorrect; 1 vocabulary without a reliable trace;
2 correct trace with some prompting; 3 independent trace plus a tradeoff and boundary.
Record the explanation, misconception, source to revisit and a new follow-up.
Do not award points for confidence or memorized jargon. Treat any exactly-once
computation claim, invented multi-host benchmark, or wrong lock order as a specific
gap to repair even if the numeric total is high.

Suggested readiness: answer architecture, ownership, concurrency and measurement
questions at level 2 or 3, then repeat weak questions using a different example.
This is a learning rubric, not a prediction about a particular employer's interview.

To begin in chat: **Explain the scheduler in 90 seconds. What problem does it solve,
what happens to one submitted job, and what was the hardest correctness issue?**
