"""Run with python -m mlscheduler.scheduler. No ML dependencies or direct DB credentials."""

import logging
import signal
from threading import Event
from urllib.error import HTTPError, URLError

from mlscheduler.client import ClusterClient
from mlscheduler.config import Settings
from mlscheduler.observability import configure_logging


def main():
    configure_logging("scheduler")
    settings = Settings()
    client = ClusterClient(settings.api_url, settings.cluster_token)
    stopping = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    while not stopping.is_set():
        try:
            count = client.post("/internal/dispatch")["assigned"]
            if count:
                logging.info("dispatch_committed", extra={"assigned": count})
        except (URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, HTTPError) and exc.code < 500:
                raise
            logging.warning("Dispatch request failed: %s", exc)
        stopping.wait(settings.poll_interval)


if __name__ == "__main__":
    main()
