FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.11.30@sha256:93b61e21202b1dab861092748e46bbd6e0e41dd84f59b9174efd2353186e1b47 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
COPY scripts ./scripts
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev && useradd --uid 10001 --create-home app
USER app
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["uvicorn", "mlscheduler.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM runtime AS worker
USER root
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --extra worker --no-dev
ENV OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
USER app
CMD ["python", "-m", "mlscheduler.worker"]

FROM worker AS test
USER root
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --extra worker
COPY tests ./tests
COPY benchmarks ./benchmarks
USER app
CMD ["pytest", "-q", "--basetemp=/tmp/mlscheduler-tests", "-p", "no:cacheprovider"]
