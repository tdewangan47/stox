import os
import tempfile
import unittest
from datetime import datetime

from tools.daily_analysis_logger import get_daily_log_path, log_stock_analysis


class TestDailyAnalysisLogger(unittest.TestCase):
    def test_creates_daily_log_and_appends_stock_entries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = log_stock_analysis(
                symbol="RELIANCE",
                company_name="Reliance Industries Ltd.",
                sector="Oil & Gas",
                result={
                    "last_price": 1350.5,
                    "structured_signal": {
                        "action_verdict": "BUY",
                        "confidence_rating": "HIGH (82%)",
                        "when_to_buy_entry": "1340 - 1355",
                        "when_to_sell_target": "1490",
                        "stop_loss": "1290",
                        "holding_horizon": "4-6 weeks",
                        "chart_patterns": "Cup & Handle",
                        "upcoming_events_note": "Q3 Earnings",
                    },
                },
                elapsed_seconds=3.45,
                status="COMPLETED",
                log_dir=tmpdir,
            )
            expected = get_daily_log_path(for_date=datetime.now().date(), log_dir=tmpdir)
            self.assertEqual(log_path, expected)
            self.assertTrue(os.path.exists(log_path))

            log_stock_analysis(
                symbol="TCS",
                company_name="Tata Consultancy Services",
                sector="IT",
                elapsed_seconds=90.0,
                status="TIMEOUT",
                error="Exceeded 90s wall-clock timeout",
                log_dir=tmpdir,
            )

            content = open(log_path, "r", encoding="utf-8").read()
            self.assertIn("STOX DAILY STOCK ANALYSIS LOG", content)
            self.assertIn("[COMPLETED] RELIANCE (Reliance Industries Ltd.)", content)
            self.assertIn("Verdict: BUY (HIGH (82%))", content)
            self.assertIn("Pattern: Cup & Handle", content)
            self.assertIn("[TIMEOUT] TCS (Tata Consultancy Services)", content)
            self.assertIn("Exceeded 90s wall-clock timeout", content)


if __name__ == "__main__":
    unittest.main()
