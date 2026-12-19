# Phase 6 answers

1. Job counts represent current state and can decrease through transitions/deletion. HTTP counters
   count process-local attempts and reset on restart; rates account for that reset.
2. The API can return valid exposition with an explicit failed DB snapshot. Scrape transport and
   database access are different dependencies. Missing state metrics must not be read as zero jobs.
3. Each UUID creates new series, consuming memory/storage and expensive queries. Use templates
   for metrics and UUIDs in bounded structured log fields instead.
4. The ASGI timer covers application body handling, dependencies and response serialization. It
   misses proxy/TCP backlog before middleware invocation and is not a job completion timer.
5. Headers can be absent or misleading; chunked bodies arrive incrementally. Count actual bytes.
6. No. One submission may replay, spawn retries and execute more than once. Request, job and
   attempt identities describe different lifetimes. Fencing governs publication, not CPU side effects.
7. The response says the API could not complete normally. A commit might have succeeded before
   its acknowledgment was lost. Reuse the same idempotency key and payload to safely resolve it.
8. Metrics reveal workload/capacity information. A scraper needs its own configured bearer header;
   an exposed endpoint must not silently bypass the optional public gate.
9. Docker constrains the whole container's actual resources and can kill it. Reservations are
   database accounting for declared requests; they neither measure usage nor isolate each job.
10. They make functional checks less vulnerable to shared-runner delays. Recovery deadlines and
    false-failure trade-offs require independent experiments, representative load and explicit SLOs.

Scenario A: inspect whether workers started, registered and remained live; check post-pause retirement,
resource fit and retry eligibility. The database/API can be healthy while no executor is available.
Start new worker incarnations rather than trying to revive an expired UUID or bypass fencing.

Scenario B: inspect Prometheus target status and API 401 request logs. Configure a mounted protected
token file for the scraper. If up=1 but database_up=0, inspect database connectivity/timeouts instead.

Exercise: cancellation moves the job from queued to cancelled. API HTTP/assignment counters reset
with its process; the database-derived job gauge retains cancelled state. Monitoring data is ephemeral.
The debugging regression test checks template/unmatched labels despite many random UUID requests.

Teach-back: a scrape can succeed while database_up=0, and even a healthy database can have no live
workers, no fitting capacity or no eligible jobs. Telemetry reports evidence at specific boundaries.
