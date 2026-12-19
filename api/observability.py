"""
Observability primitives for the Stox Starlette API:
- Thread-safe in-memory Prometheus metrics registry (`MetricsRegistry`)
- `ObservabilityMiddleware` for X-Request-ID propagation, timing, metrics, and JSON access logs
- `metrics_endpoint` returning Prometheus text exposition format (0.0.4)
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

http_logger = logging.getLogger("stox.http")


def _escape_prom_label(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace('"', '\\"')
    )


def _status_class(status_code: int) -> str:
    return f"{int(status_code) // 100}xx"


class MetricsRegistry:
    """Thread-safe in-memory HTTP metrics registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._start_time: float = time.monotonic()
        # key: (method, path_template, status_class) -> [count, duration_seconds_sum]
        self._requests: Dict[Tuple[str, str, str], Tuple[int, float]] = {}

    @property
    def start_time(self) -> float:
        return self._start_time

    def uptime_seconds(self) -> float:
        return max(0.0, time.monotonic() - self._start_time)

    def record(
        self,
        method: str,
        path_template: str,
        status_class: str,
        duration_seconds: float,
    ) -> None:
        key = (method.upper(), path_template, status_class)
        dur = max(0.0, float(duration_seconds))
        with self._lock:
            count, total_dur = self._requests.get(key, (0, 0.0))
            self._requests[key] = (count + 1, total_dur + dur)

    def snapshot(self) -> Dict[Tuple[str, str, str], Tuple[int, float]]:
        with self._lock:
            return dict(self._requests)

    def reset(self) -> None:
        with self._lock:
            self._requests.clear()
            self._start_time = time.monotonic()

    def render_prometheus(self) -> str:
        snap = self.snapshot()
        uptime = self.uptime_seconds()

        lines = [
            "# HELP stox_http_requests_total Total HTTP requests processed by Stox API.",
            "# TYPE stox_http_requests_total counter",
        ]
        for (method, path, status_cls), (count, _dur) in sorted(snap.items()):
            labels = (
                f'method="{_escape_prom_label(method)}",'
                f'path="{_escape_prom_label(path)}",'
                f'status_class="{_escape_prom_label(status_cls)}"'
            )
            lines.append(f"stox_http_requests_total{{{labels}}} {count}")

        lines.extend([
            "# HELP stox_http_request_duration_seconds_sum Total HTTP request duration in seconds.",
            "# TYPE stox_http_request_duration_seconds_sum counter",
        ])
        for (method, path, status_cls), (_count, dur) in sorted(snap.items()):
            labels = (
                f'method="{_escape_prom_label(method)}",'
                f'path="{_escape_prom_label(path)}",'
                f'status_class="{_escape_prom_label(status_cls)}"'
            )
            lines.append(f"stox_http_request_duration_seconds_sum{{{labels}}} {dur:.6f}")

        lines.extend([
            "# HELP stox_http_request_duration_seconds_count Total HTTP request duration observations.",
            "# TYPE stox_http_request_duration_seconds_count counter",
        ])
        for (method, path, status_cls), (count, _dur) in sorted(snap.items()):
            labels = (
                f'method="{_escape_prom_label(method)}",'
                f'path="{_escape_prom_label(path)}",'
                f'status_class="{_escape_prom_label(status_cls)}"'
            )
            lines.append(f"stox_http_request_duration_seconds_count{{{labels}}} {count}")

        lines.extend([
            "# HELP stox_uptime_seconds Process uptime in seconds.",
            "# TYPE stox_uptime_seconds gauge",
            f"stox_uptime_seconds {uptime:.6f}",
        ])

        return "\n".join(lines) + "\n"


metrics_registry = MetricsRegistry()


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """
    Starlette middleware that:
    - Generates or propagates X-Request-ID (UUID4 hex[:12])
    - Measures request duration and attaches X-Request-ID to the response
    - Records per-(method, path_template, status_class) metrics
    - Emits a compact JSON access log line via logging.getLogger("stox.http")
    """

    def __init__(self, app, registry: Optional[MetricsRegistry] = None) -> None:
        super().__init__(app)
        self.registry = registry if registry is not None else metrics_registry

    async def dispatch(self, request: Request, call_next) -> Response:
        incoming_id = (request.headers.get("x-request-id") or "").strip()
        request_id = incoming_id if incoming_id else uuid.uuid4().hex[:12]
        request.state.request_id = request_id

        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            duration_s = max(0.0, time.perf_counter() - start)
            duration_ms = round(duration_s * 1000.0, 2)
            route = request.scope.get("route")
            path_template = getattr(route, "path", None) or request.url.path
            method = request.method.upper()

            self.registry.record(
                method=method,
                path_template=path_template,
                status_class=_status_class(status_code),
                duration_seconds=duration_s,
            )

            log_record = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "request_id": request_id,
                "method": method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": duration_ms,
            }
            http_logger.info(json.dumps(log_record, separators=(",", ":")))


async def metrics_endpoint(request: Request) -> PlainTextResponse:
    """Return Prometheus text exposition metrics."""
    registry = getattr(request.app.state, "metrics_registry", None) or metrics_registry
    return PlainTextResponse(
        content=registry.render_prometheus(),
        media_type=PROMETHEUS_CONTENT_TYPE,
    )
