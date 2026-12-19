import unittest
from unittest.mock import MagicMock, patch
from starlette.testclient import TestClient

from api.main import create_app
from api import routes as api_routes


class TestAnalyzePreviewEndpoint(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8765")
        self.headers = {"X-Stox-Request": "1"}

    def test_rejects_invalid_symbol(self):
        resp = self.client.post(
            "/api/analyze-preview",
            json={"symbol": "BAD$$SYM!"},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 400)

    def test_preview_analyzes_without_adding_to_catalog(self):
        mock_workflow = MagicMock()
        mock_stock = {
            "symbol": "TESTCO",
            "name": "Test Company",
            "sector": "IT",
            "verdict": "BUY",
            "score": 78.5,
            "ml_win_prob": 66.2,
        }

        with patch.object(api_routes, "_load_symbols_list", return_value=[{"symbol": "RELIANCE"}]), \
             patch.object(api_routes, "add_symbol_to_json") as mock_add, \
             patch.object(api_routes, "get_single_stock_data", return_value=mock_stock), \
             patch.object(api_routes, "_get_manager", side_effect=lambda req, name: (lambda: mock_workflow) if name == "get_workflow" else MagicMock()):
            resp = self.client.post(
                "/api/analyze-preview",
                json={"symbol": "TESTCO", "name": "Test Company", "sector": "IT"},
                headers=self.headers,
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["symbol"], "TESTCO")
        self.assertFalse(body["in_catalog"])
        self.assertEqual(body["stock"]["verdict"], "BUY")
        mock_workflow.run_analysis.assert_called_once_with(
            "TESTCO", company_name="Test Company", sector="IT", force_refresh=True
        )
        mock_add.assert_not_called()


if __name__ == "__main__":
    unittest.main()
