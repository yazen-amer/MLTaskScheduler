"""Small synchronous internal HTTP client; ownership makes operations safe to retry."""

import json
from urllib.request import Request, urlopen


class ClusterClient:
    def __init__(self, base_url: str, token: str):
        self.base_url, self.token = base_url.rstrip("/"), token

    def post(self, path: str, body: dict | None = None):
        request = Request(
            self.base_url + path,
            method="POST",
            data=json.dumps(body or {}).encode(),
            headers={"Content-Type": "application/json", "X-Cluster-Token": self.token},
        )
        with urlopen(request, timeout=5) as response:
            return json.load(response)
