"""
Unit tests for P1 Health Probes (/healthz and /readyz) in api/routes.py.
Supports both Starlette TestClient (when starlette + httpx are installed)
and direct async handler invocation (with lightweight starlette stubs when
starlette is not installed in the active virtualenv).
"""

import asyncio
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from unittest.mock import patch


class _FakeCacheManager:
    """Minimal SQLite-backed stub matching CacheManager._get_connection()."""

    def __init__(self, fail: bool = False):
        self._fail = fail

    @contextmanager
    def _get_connection(self):
        if self._fail:
            raise sqlite3.OperationalError("simulated db failure")
        conn = sqlite3.connect(":memory:")
        try:
            yield conn
        finally:
            conn.close()


def _install_starlette_stubs_if_missing():
    """Install minimal starlette module stubs when starlette is not installed."""
    try:
        import starlette  # noqa: F401
        return []
    except ModuleNotFoundError:
        pass

    class _StubRoute:
        def __init__(self, path, endpoint, methods=None):
            self.path = path
            self.endpoint = endpoint
            self.methods = methods or ["GET"]

    class _StubResponse:
        def __init__(self, content="", status_code=200, media_type=None, headers=None):
            self.body = content.encode("utf-8") if isinstance(content, str) else content
            self.status_code = status_code
            self.media_type = media_type
            self.headers = headers or {}

    class _StubRequest:
        pass

    starlette_mod = types.ModuleType("starlette")
    routing_mod = types.ModuleType("starlette.routing")
    routing_mod.Route = _StubRoute
    responses_mod = types.ModuleType("starlette.responses")
    responses_mod.Response = _StubResponse
    requests_mod = types.ModuleType("starlette.requests")
    requests_mod.Request = _StubRequest

    injected = {
        "starlette": starlette_mod,
        "starlette.routing": routing_mod,
        "starlette.responses": responses_mod,
        "starlette.requests": requests_mod,
    }
    for name, mod in injected.items():
        sys.modules[name] = mod
    return list(injected.keys())


class TestHealthProbes(unittest.TestCase):
    """Tests for GET /healthz and GET /readyz."""

    @classmethod
    def setUpClass(cls):
        cls._injected_modules = _install_starlette_stubs_if_missing()
        cls.routes_mod = importlib.import_module("api.routes")

    @classmethod
    def tearDownClass(cls):
        if cls._injected_modules:
            sys.modules.pop("api.routes", None)
            for name in cls._injected_modules:
                sys.modules.pop(name, None)

    def setUp(self):
        self._orig_managers = dict(self.routes_mod._managers)

    def tearDown(self):
        self.routes_mod._managers = self._orig_managers

    def test_routes_registered(self):
        paths = {r.path for r in self.routes_mod.routes}
        self.assertIn("/healthz", paths)
        self.assertIn("/readyz", paths)

    def test_healthz_direct(self):
        resp = asyncio.run(self.routes_mod.healthz(None))
        self.assertEqual(resp.status_code, 200)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["status"], "ok")
        self.assertIn("engine", body)
        self.assertIn("timestamp", body)

    def test_readyz_healthy(self):
        with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            self.routes_mod._managers["cache_mgr"] = _FakeCacheManager(fail=False)
            with patch.object(self.routes_mod, "SYMBOLS_PARQUET_PATH", tmp_path):
                resp = asyncio.run(self.routes_mod.readyz(None))
            self.assertEqual(resp.status_code, 200)
            body = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(body["status"], "ready")
            self.assertEqual(body["checks"], {"sqlite": True, "symbols_parquet": True})
            self.assertIn("timestamp", body)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_readyz_sqlite_failure(self):
        with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            self.routes_mod._managers["cache_mgr"] = _FakeCacheManager(fail=True)
            with patch.object(self.routes_mod, "SYMBOLS_PARQUET_PATH", tmp_path):
                resp = asyncio.run(self.routes_mod.readyz(None))
            self.assertEqual(resp.status_code, 503)
            body = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(body["status"], "not_ready")
            self.assertEqual(body["checks"], {"sqlite": False, "symbols_parquet": True})
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_readyz_missing_symbols_parquet(self):
        self.routes_mod._managers["cache_mgr"] = _FakeCacheManager(fail=False)
        with patch.object(self.routes_mod, "SYMBOLS_PARQUET_PATH", "/nonexistent/path/symbols.parquet"):
            resp = asyncio.run(self.routes_mod.readyz(None))
        self.assertEqual(resp.status_code, 503)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["status"], "not_ready")
        self.assertEqual(body["checks"], {"sqlite": True, "symbols_parquet": False})

    def test_starlette_testclient_if_available(self):
        if self._injected_modules:
            self.skipTest("starlette not installed in virtualenv")
        try:
            from starlette.applications import Starlette
            from starlette.testclient import TestClient
        except Exception:
            self.skipTest("starlette/httpx TestClient not available")

        with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            self.routes_mod._managers["cache_mgr"] = _FakeCacheManager(fail=False)
            app = Starlette(routes=self.routes_mod.routes)
            client = TestClient(app)

            r_health = client.get("/healthz")
            self.assertEqual(r_health.status_code, 200)
            self.assertEqual(r_health.json()["status"], "ok")

            with patch.object(self.routes_mod, "SYMBOLS_PARQUET_PATH", tmp_path):
                r_ready = client.get("/readyz")
            self.assertEqual(r_ready.status_code, 200)
            self.assertEqual(r_ready.json()["status"], "ready")
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)


if __name__ == "__main__":
    unittest.main()
