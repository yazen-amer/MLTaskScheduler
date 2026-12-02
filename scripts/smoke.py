"""Run a real HTTP lifecycle check; no third-party client dependencies required."""

import argparse
import json
from urllib.request import Request, urlopen
from uuid import UUID


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--verify-job", type=UUID)
    args = parser.parse_args()

    def request(path, method="GET", body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request(
            args.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=10) as response:
            return response.status, json.load(response)

    assert request("/health/ready") == (200, {"status": "ready"})
    if args.verify_job:
        code, job = request(f"/v1/jobs/{args.verify_job}")
        assert code == 200 and job["status"] == "cancelled" and job["version"] == 2
        print(f"Persistence check passed: {args.verify_job}")
        return
    code, job = request("/v1/jobs", "POST", {"kind": "inference"})
    assert code == 201 and job["status"] == "queued" and job["version"] == 1
    path = f"/v1/jobs/{job['id']}"
    assert request(path) == (200, job)
    code, cancelled = request(path + "/cancel", "POST")
    assert code == 200 and cancelled["status"] == "cancelled" and cancelled["version"] == 2
    assert request(path + "/cancel", "POST") == (200, cancelled)
    print(f"HTTP lifecycle check passed; persisted job: {job['id']}")


if __name__ == "__main__":
    main()
