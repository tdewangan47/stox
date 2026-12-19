"""
Integration tests for company, earnings, and financial API endpoints in Starlette (`api.main:app`).
"""

import unittest

from starlette.testclient import TestClient

from api.main import app


class TestDashboardCompanyFinancialEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers = {"Host": "127.0.0.1:8765"}

    def _get_json_response(self, path):
        resp = self.client.get(path, headers=self.headers)
        self.assertEqual(resp.status_code, 200, f"Expected 200 for {path}, got {resp.status_code}")
        return resp.json()

    def test_company_profile_endpoint(self):
        """GET /api/company/INFY returns company profile and governance."""
        data = self._get_json_response("/api/company/INFY")
        self.assertEqual(data.get("ticker"), "INFY")
        self.assertIn("governanceGrade", data)
        self.assertIn("earningsQuality", data)

    def test_earnings_endpoint(self):
        """GET /api/earnings/TCS returns earnings quality structure."""
        data = self._get_json_response("/api/earnings/TCS")
        self.assertIn("reportedPAT", data)
        self.assertIn("sustainablePAT", data)
        self.assertIn("exceptionalItems", data)

    def test_financial_endpoints(self):
        """GET /api/financial/INFY/income, balance, cashflow returns statements."""
        inc = self._get_json_response("/api/financial/INFY/income")
        self.assertIsInstance(inc, list)
        self.assertIn("reportedPAT", inc[0])

        bal = self._get_json_response("/api/financial/INFY/balance")
        self.assertIsInstance(bal, list)
        self.assertIn("totalDebt", bal[0])

        cf = self._get_json_response("/api/financial/INFY/cashflow")
        self.assertIsInstance(cf, list)
        self.assertIn("cashFromOperations", cf[0])


if __name__ == "__main__":
    unittest.main()
