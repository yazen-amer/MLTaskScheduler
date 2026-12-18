"""Recovery SQL/latency experiment on an isolated PostgreSQL schema; no job throughput claim."""

import argparse
import hashlib
import json
import os
import platform
import sys
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

from sqlalchemy import create_engine, event, text

sys.path.insert(0, str(Path(__file__).parent))
from reference_recovery import recover as reference

from mlscheduler.clock import database_now
from mlscheduler.db import Base, make_session_factory
from mlscheduler.models import Worker
from mlscheduler.recovery import recover as candidate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output path; prior observations are never overwritten")
    admin = create_engine(os.environ["MLS_DATABASE_URL"])
    schema = "bench_" + uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(admin.url.update_query_dict({"options": f"-csearch_path={schema}"}))
    factory = make_session_factory(engine)
    rows = []
    count = [0]

    def statement(*_):
        count[0] += 1

    try:
        Base.metadata.create_all(engine)
        for workers in (0, 16, 128):
            with factory() as session:
                session.query(Worker).delete()
                now = database_now(session)
                for i in range(workers):
                    retired = i % 2 == 0
                    session.add(
                        Worker(
                            id=UUID(int=i + 1),
                            name=f"fixture-{i}",
                            cpu=2,
                            memory_mb=1024,
                            max_jobs=2,
                            retired=retired,
                            accepting=not retired,
                            expires_at=now + timedelta(days=1),
                        )
                    )
                session.commit()
            for trial in range(5):
                versions = [("reference", reference), ("candidate", candidate)]
                if trial % 2:
                    versions.reverse()
                for name, function in versions:
                    samples = []
                    for _ in range(10):
                        count[0] = 0
                        event.listen(engine, "before_cursor_execute", statement)
                        try:
                            with factory() as session:
                                start = perf_counter()
                                recovered = function(session)
                                elapsed = (perf_counter() - start) * 1000
                        finally:
                            event.remove(engine, "before_cursor_execute", statement)
                        assert recovered == 0
                        samples.append({"elapsed_ms": elapsed, "sql_statements": count[0]})
                    rows.append(
                        {"workers": workers, "trial": trial, "version": name, "samples": samples}
                    )
        evidence = {
            "scope": "idle recovery transaction, including SQL/ORM/commit; excludes HTTP and ML",
            "python": platform.python_version(),
            "platform": platform.platform(),
            "reference_source_sha256": hashlib.sha256(
                Path(__file__).with_name("reference_recovery.py").read_bytes()
            ).hexdigest(),
            "candidate_source_sha256": hashlib.sha256(
                Path("/app/src/mlscheduler/recovery.py").read_bytes()
            ).hexdigest(),
            "postgres": admin.connect().execute(text("select version()")).scalar(),
            "fixture": "no active jobs, half workers retired; fresh session per invocation",
            "warmup": "none; five alternating-order trials, every sample retained",
            "records": rows,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(f"Saved {len(rows)} recovery trial groups to {args.output}")
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


if __name__ == "__main__":
    main()
