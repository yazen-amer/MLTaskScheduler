FROM python:3.12-slim AS runtime
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.11.30 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --frozen --no-dev --no-cache && useradd --uid 10001 --create-home app
USER app
ENV PATH="/app/.venv/bin:$PATH"
CMD ["uvicorn", "mlscheduler.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

FROM runtime AS worker
USER root
RUN uv sync --frozen --extra worker --no-dev --no-cache
ENV OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
USER app
CMD ["python", "-m", "mlscheduler.worker"]

FROM worker AS test
USER root
RUN uv sync --frozen --extra worker --no-cache
COPY tests ./tests
USER app
CMD ["pytest", "-q", "--basetemp=/tmp/mlscheduler-tests", "-p", "no:cacheprovider"]
