# Edge agent (CPU). Build context = repository root:
#   docker build -f edge/Dockerfile --build-arg APP_VERSION="$(node -p "require('./package.json').version")" -t cctv-edge .
# docker-compose: build: { context: ., dockerfile: edge/Dockerfile }
# APP_VERSION (the root package.json version) is reported in heartbeats and on every log line; without it: "dev".
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

# ffmpeg: H.264 clip encoding (libx264, +faststart); libgl/glib: OpenCV runtime libraries.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY contracts/pyproject.toml /app/contracts/pyproject.toml
COPY contracts/cctv_contracts /app/contracts/cctv_contracts
COPY edge/pyproject.toml edge/README.md /app/edge/
COPY edge/edge_agent /app/edge/edge_agent

# CPU inference with plain onnxruntime; the zen extra enables EDGE_RULE_EVALUATOR=zen.
RUN pip install /app/contracts "/app/edge[zen]" onnxruntime

RUN useradd --create-home --uid 10001 edge \
    && mkdir -p /data /models \
    && chown -R edge:edge /data /models
USER edge

ARG APP_VERSION=dev
ENV EDGE_ENV=production \
    APP_VERSION=${APP_VERSION} \
    EDGE_DATA_DIR=/data \
    EDGE_MODELS_DIR=/models \
    EDGE_HTTP_PORT=8090
VOLUME ["/data"]
EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=4).status == 200 else 1)"

ENTRYPOINT ["python", "-m", "edge_agent"]
CMD ["run"]
