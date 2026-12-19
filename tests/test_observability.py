"""Tests for api/observability.py and stox.py backup helper."""

from __future__ import annotations

import json
import logging
import re
import tempfile
import unittest
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from api.observability import (
    MetricsRegistry,
    ObservabilityMiddleware,
    PROMETHEUS_CONTENT_TYPE,
    metrics_endpoint,
)
import stox


def _build_test_app() -> tuple[Starlette, MetricsRegistry]:
    registry = MetricsRegistry()

    async def ping(request):
        return JSONResponse({"ok": True})

    async def stock_detail(request):
        return JSONResponse({"symbol": request.path_params["symbol"]})

    app = Starlette(
        routes=[
            Route("/api/ping", ping, methods=["GET"]),
            Route("/api/stocks/{symbol}", stock_detail, methods=["GET"]),
            Route("/metrics", metrics_endpoint, methods=["GET"]),
        ]
    )
    app.state.metrics_registry = registry
    app.add_middleware(ObservabilityMiddleware, registry=registry)
    return app, registry


class TestObservabilityMiddlewareAndMetrics(unittest.TestCase):
    def test_generates_and_propagates_request_id_and_logs_json(self):
        app, _registry = _build_test_app()
        client = TestClient(app)

        with self.assertLogs("stox.http", level=logging.INFO) as cm:
            resp_gen = client.get("/api/ping")
            resp_prop = client.get("/api/stocks/RELIANCE", headers={"X-Request-ID": "req-custom-42"})

        self.assertEqual(resp_gen.status_code, 200)
        gen_id = resp_gen.headers.get("X-Request-ID", "")
        self.assertRegex(gen_id, r"^[0-9a-f]{12}$")

        self.assertEqual(resp_prop.status_code, 200)
        self.assertEqual(resp_prop.headers.get("X-Request-ID"), "req-custom-42")

        self.assertEqual(len(cm.records), 2)
        first_log = json.loads(cm.records[0].getMessage())
        second_log = json.loads(cm.records[1].getMessage())

        for payload in (first_log, second_log):
            for key in ("ts", "request_id", "method", "path", "status", "duration_ms"):
                self.assertIn(key, payload)

        self.assertEqual(first_log["request_id"], gen_id)
        self.assertEqual(first_log["method"], "GET")
        self.assertEqual(first_log["path"], "/api/ping")
        self.assertEqual(first_log["status"], 200)
        self.assertGreaterEqual(first_log["duration_ms"], 0.0)

        self.assertEqual(second_log["request_id"], "req-custom-42")
        self.assertEqual(second_log["path"], "/api/stocks/RELIANCE")

    def test_metrics_endpoint_prometheus_output(self):
        app, _registry = _build_test_app()
        client = TestClient(app)

        client.get("/api/stocks/TCS")
        client.get("/api/stocks/INFY")
        client.get("/api/does-not-exist")

        resp = client.get("/metrics")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), PROMETHEUS_CONTENT_TYPE)

        body = resp.text
        self.assertIn("stox_http_requests_total", body)
        self.assertIn("stox_http_request_duration_seconds_sum", body)
        self.assertIn("stox_http_request_duration_seconds_count", body)
        self.assertIn("stox_uptime_seconds", body)
        self.assertIn(
            'stox_http_requests_total{method="GET",path="/api/stocks/{symbol}",status_class="2xx"} 2',
            body,
        )
        self.assertIn(
            'stox_http_requests_total{method="GET",path="/api/does-not-exist",status_class="4xx"} 1',
            body,
        )


class TestStoxBackupHelper(unittest.TestCase):
    def test_backup_copies_only_durable_files_and_excludes_sensitive_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage_dir = Path(tmp) / "storage"
            storage_dir.mkdir(parents=True, exist_ok=True)

            # Durable files (3 of 4 present)
            (storage_dir / "symbols.parquet").write_bytes(b"symbols-data")
            (storage_dir / "candles.parquet").write_bytes(b"candles-data")
            (storage_dir / "trade_journal.db").write_bytes(b"journal-data")

            # Excluded / sensitive files
            (storage_dir / "cache.db").write_bytes(b"ephemeral-cache")
            (storage_dir / "kite_token.json").write_text('{"access_token":"secret"}', encoding="utf-8")
            (storage_dir / "my_holdings.json").write_text('{"holdings":[]}', encoding="utf-8")
            (storage_dir / ".env").write_text("KITE_API_SECRET=topsecret\n", encoding="utf-8")

            dest_dir, copied = stox.backup_durable_storage(storage_dir=storage_dir)

            self.assertTrue(dest_dir.is_dir())
            self.assertEqual(dest_dir.parent, storage_dir / "backups")
            self.assertRegex(dest_dir.name, r"^\d{8}_\d{6}$")

            self.assertEqual(sorted(copied), ["candles.parquet", "symbols.parquet", "trade_journal.db"])
            actual_files = sorted(p.name for p in dest_dir.iterdir())
            self.assertEqual(actual_files, ["candles.parquet", "symbols.parquet", "trade_journal.db"])

            # Verify contents & exclusions
            self.assertEqual((dest_dir / "symbols.parquet").read_bytes(), b"symbols-data")
            for forbidden in ("cache.db", "kite_token.json", "my_holdings.json", ".env"):
                self.assertFalse((dest_dir / forbidden).exists())


if __name__ == "__main__":
    unittest.main()
