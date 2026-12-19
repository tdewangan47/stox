"""
Backend <-> Frontend API contract and route parity tests.
Verifies that:
1. Every static /api/... endpoint referenced by Angular's ApiService is handled in api/routes.py.
2. Core GET endpoints return valid, NaN-free JSON with expected top-level types via Starlette.
"""

import json
import os
import re
import unittest

from starlette.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ApiContractAndParityTests(unittest.TestCase):
    def test_frontend_api_routes_exist_in_api_routes(self):
        api_ts_path = os.path.join(ROOT, "frontend", "src", "app", "core", "services", "api.service.ts")
        routes_py_path = os.path.join(ROOT, "api", "routes.py")

        with open(api_ts_path, "r", encoding="utf-8") as f:
            ts_src = f.read()
        with open(routes_py_path, "r", encoding="utf-8") as f:
            py_src = f.read()

        # Extract literal `/api/...` route prefixes from ApiService comments/calls
        raw_paths = re.findall(r"(?:GET|POST)\s+(/api/[a-zA-Z0-9_\-/]+)", ts_src)
        static_paths = sorted({p.rstrip("/") for p in raw_paths if not p.endswith("/api")})
        self.assertGreater(len(static_paths), 15, "Expected >15 documented API routes in api.service.ts")

        optional_routes = {"/api/ticker", "/api/bulletin", "/api/chart"}
        missing = [p for p in static_paths if p not in optional_routes and p not in py_src]
        self.assertEqual(
            missing,
            [],
            f"Frontend ApiService references /api routes not found in api/routes.py: {missing}",
        )

    def test_core_get_endpoints_return_valid_json(self):
        from api.main import app

        client = TestClient(app)
        headers = {"Host": "127.0.0.1:8765"}

        endpoints = [
            ("/api/status", dict),
            ("/api/quotes", (list, dict)),
            ("/api/accuracy", dict),
            ("/api/events", (list, dict)),
            ("/api/catalysts/early-warning", (list, dict)),
            ("/api/sector-cycles", dict),
            ("/api/command-center", dict),
        ]

        for path, expected_type in endpoints:
            with self.subTest(endpoint=path):
                resp = client.get(path, headers=headers)
                self.assertEqual(resp.status_code, 200, f"Expected HTTP 200 for {path}, got {resp.status_code}")

                raw = resp.text
                # Strict JSON parse (rejects NaN/Infinity)
                parsed = json.loads(
                    raw,
                    parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"Invalid JSON constant {c}")),
                )
                self.assertIsInstance(parsed, expected_type, f"Unexpected JSON type for {path}: {type(parsed)}")


if __name__ == "__main__":
    unittest.main()
