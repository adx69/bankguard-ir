# Single service: CLI, pipeline and web interface. CPU only; no model weights are included or downloaded.
# Build-time downloads (base image, uv, pinned wheels) happen once. At runtime the container makes no
# outbound requests.
FROM ghcr.io/astral-sh/uv:0.13.1 AS uv

FROM python:3.13-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13-slim
RUN useradd --create-home --uid 10001 bankguard && mkdir -p /data && chown bankguard /data
COPY --from=build /opt/venv /opt/venv
COPY benchmarks/results /app/benchmarks/results
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    BANKGUARD_HOME=/data \
    BANKGUARD_RESULTS=/app/benchmarks/results \
    BANKGUARD_HOST=0.0.0.0 \
    BANKGUARD_PORT=8000 \
    BANKGUARD_ALLOWED_HOSTS=127.0.0.1,localhost
WORKDIR /app
USER bankguard
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]
# Listens on all interfaces inside the container only; compose.yaml publishes it on the host's loopback.
CMD ["bankguard", "demo", "--seed-if-empty"]
