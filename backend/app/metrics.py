"""Prometheus metrics (``GET /metrics``)."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("cctv_http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "cctv_http_request_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
INGEST_MESSAGES = Counter("cctv_ingest_messages_total", "Edge messages ingested", ["transport", "kind", "outcome"])
INGEST_FAILURES = Counter("cctv_ingest_failures_total", "Edge messages moved to the dead-letter table", ["transport"])
ALERT_DELIVERIES = Counter("cctv_alert_deliveries_total", "Alert delivery outcomes", ["channel", "status"])
ALERT_LATENCY = Histogram(
    "cctv_alert_latency_seconds",
    "Time from event trigger to successful notification",
    ["channel"],
    buckets=(0.5, 1, 2, 3, 5, 7.5, 10, 15, 30, 60, 300),
)
WS_CLIENTS = Gauge("cctv_ws_clients", "Connected realtime WebSocket clients")
LIVE_VIEWERS = Gauge("cctv_live_viewers", "Connected live-view WebSocket clients")
LLM_CALLS = Counter("cctv_llm_calls_total", "LLM gateway calls", ["alias", "outcome"])
