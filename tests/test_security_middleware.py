import os
import unittest
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from api.security import MAX_BODY_BYTES, SecurityMiddleware


def _build_test_app() -> Starlette:
    async def healthz(request):
        return JSONResponse({"status": "ok"})

    async def readyz(request):
        return JSONResponse({"status": "ready"})

    async def echo(request):
        return JSONResponse({"ok": True})

    app = Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/readyz", readyz, methods=["GET"]),
            Route("/api/test", echo, methods=["GET", "POST", "PUT", "PATCH"]),
        ]
    )
    app.add_middleware(SecurityMiddleware)
    return app


class TestSecurityMiddleware(unittest.TestCase):
    def setUp(self):
        self.app = _build_test_app()
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8765")

    def test_security_headers_present_on_responses(self):
        with patch.dict(os.environ, {"STOX_API_TOKEN": ""}, clear=False):
            resp = self.client.get("/api/test")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(
            resp.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin"
        )

    def test_oversized_content_length_returns_413(self):
        with patch.dict(os.environ, {"STOX_API_TOKEN": ""}, clear=False):
            for method in ("POST", "PUT", "PATCH"):
                resp = self.client.request(
                    method,
                    "/api/test",
                    headers={"Content-Length": str(MAX_BODY_BYTES + 1)},
                )
                self.assertEqual(resp.status_code, 413, f"Expected 413 for {method}")
                self.assertEqual(resp.json(), {"error": "Payload too large"})
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")

    def test_bearer_auth_gate_when_token_set(self):
        secret = "super-secret-stox-token"
        with patch.dict(os.environ, {"STOX_API_TOKEN": secret}, clear=False):
            # Missing token -> 401
            resp_missing = self.client.get("/api/test")
            self.assertEqual(resp_missing.status_code, 401)
            self.assertEqual(resp_missing.json(), {"error": "Unauthorized"})

            # Wrong token -> 401
            resp_wrong = self.client.get(
                "/api/test", headers={"Authorization": "Bearer wrong-token"}
            )
            self.assertEqual(resp_wrong.status_code, 401)
            self.assertEqual(resp_wrong.json(), {"error": "Unauthorized"})

            # Valid Bearer token -> 200
            resp_valid = self.client.get(
                "/api/test", headers={"Authorization": f"Bearer {secret}"}
            )
            self.assertEqual(resp_valid.status_code, 200)
            self.assertEqual(resp_valid.json(), {"ok": True})

            # /healthz and /readyz remain accessible without token
            resp_health = self.client.get("/healthz")
            self.assertEqual(resp_health.status_code, 200)
            resp_ready = self.client.get("/readyz")
            self.assertEqual(resp_ready.status_code, 200)


if __name__ == "__main__":
    unittest.main()
