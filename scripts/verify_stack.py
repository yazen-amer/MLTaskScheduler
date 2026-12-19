"""Functional verification against the dedicated CI Compose stack, not the development DB."""

import json
import os
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request(path, body=None, authorized=True):
    headers = {"Content-Type": "application/json"}
    if authorized:
        headers["Authorization"] = "Bearer " + os.environ["VERIFY_API_TOKEN"]
    req = Request(
        os.environ["MLS_API_URL"] + path,
        headers=headers,
        data=None if body is None else json.dumps(body).encode(),
    )
    with urlopen(req, timeout=15) as response:
        assert response.headers["X-Request-ID"]
        raw = response.read()
        return raw.decode() if path == "/metrics" else json.loads(raw)


def main():
    try:
        request("/v1/jobs", authorized=False)
        raise AssertionError("Unauthenticated API request accepted")
    except HTTPError as error:
        assert error.code == 401
    deadline = monotonic() + 240
    while len([w for w in request("/v1/workers") if not w["retired"]]) != 2:
        assert monotonic() < deadline, "Two independent workers did not register"
        sleep(0.25)
    jobs = [
        request(
            "/v1/jobs",
            {"kind": "inference" if i % 2 == 0 else "training", "parameters": {"seed": i}},
        )
        for i in range(8)
    ]
    while True:
        jobs = [request("/v1/jobs/" + j["id"]) for j in jobs]
        if all(j["status"] in ("succeeded", "failed") for j in jobs):
            break
        assert monotonic() < deadline, "Jobs did not finish"
        sleep(0.5)
    assert all(j["status"] == "succeeded" and j["result"]["device"] == "cpu" for j in jobs)
    assert len({j["result"]["hostname"] for j in jobs}) == 2
    histories = [request(f"/v1/jobs/{j['id']}/attempts") for j in jobs]
    assert all(h[-1]["status"] == "succeeded" for h in histories)
    workers = request("/v1/workers")
    assert all(
        w["reserved_cpu"] == w["reserved_memory_mb"] == w["reserved_jobs"] == 0 for w in workers
    )
    metrics = request("/metrics")
    assert 'mlscheduler_jobs{state="succeeded"} 8.0' in metrics
    assert "mlscheduler_http_requests_total" in metrics
    print(
        json.dumps(
            {
                "scope": "functional CI stack; not a benchmark",
                "jobs": jobs,
                "attempts": histories,
                "workers": workers,
                "metrics": metrics,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
