# Python 3.11 (development uses 3.11.9; the newest 3.11 patch carries the system security fixes), pinned by digest. Built by Cloud Build for Cloud Run.
FROM python:3.11.18-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1 AS packages
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: \
    --prefix=/install -r requirements.txt

FROM python:3.11.18-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
RUN useradd --system --uid 10001 --create-home analyst
WORKDIR /app
COPY --from=packages /install /usr/local
# Only what the service needs. The files stay owned by root, so the app cannot change its own
# code or data. No answer key, tests, scripts or evaluation code.
COPY main.py ./
COPY src ./src
COPY web ./web
COPY data/experiments.duckdb ./data/experiments.duckdb
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 AGENTSTATE_QUIET=1 \
    LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false DO_NOT_TRACK=1
USER analyst
# One worker: the request limits are counted in the process.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
