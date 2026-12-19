import os
import tempfile
import unittest
from unittest.mock import patch

from tools.alert_dispatcher import _SENT_KEYS, dispatch_alert, format_alert_message
from tools.nse_microstructure import (
    compute_sector_relative_strength,
    parse_fii_dii_payload,
    parse_option_chain_summary,
)
from tools.portfolio_analytics import compute_portfolio_heat
from tools.risk_tools import estimate_round_trip_cost_pct
from tools.trade_journal import TradeJournal


class Phase2And3TraderWorkflowTests(unittest.TestCase):
    def test_round_trip_cost_scales_with_liquidity(self):
        self.assertEqual(estimate_round_trip_cost_pct(100.0), 0.31)   # Large/liquid
        self.assertEqual(estimate_round_trip_cost_pct(25.0), 0.38)    # Mid
        self.assertEqual(estimate_round_trip_cost_pct(3.0), 0.51)     # Small/illiquid

    def test_portfolio_heat_and_string_sl_parsing(self):
        holdings = [
            {"symbol": "TCS", "quantity": 10, "last_price": 4000.0, "short_term_stop_loss": "Rs. 3800.00"},
            {"symbol": "INFY", "quantity": 10, "last_price": 1500.0, "short_term_stop_loss": "N/A"},
        ]
        # TCS risk = 10 * 200 = 2000; INFY fallback 8% = 10 * 1500 * 0.08 = 1200 -> total 3200 / 55000 = 5.82%
        heat = compute_portfolio_heat(holdings, total_capital=55000.0, max_heat_pct=6.0)
        self.assertEqual(heat["total_open_risk_rs"], 3200.0)
        self.assertEqual(heat["positions_without_stop"], 1)
        self.assertEqual(heat["heat_status"], "SAFE")

        heat_crit = compute_portfolio_heat(holdings, total_capital=30000.0, max_heat_pct=6.0)
        self.assertEqual(heat_crit["heat_status"], "CRITICAL")

    def test_alert_dispatcher_formatting_and_dedup(self):
        _SENT_KEYS.clear()
        payload = {
            "symbol": "RELIANCE",
            "status": "INTRADAY_TRIGGER_CROSSED",
            "action_flag": "BUY CONFIRMED",
            "current_price": 1350.0,
            "trigger_price": 1340.0,
            "target_price": 1480.0,
            "stop_loss": 1290.0,
            "profit_potential_pct": 9.6,
        }
        msg = format_alert_message("trigger_crossed", payload)
        self.assertIn("RELIANCE", msg)
        self.assertIn("1350.0", msg)

        # Unconfigured -> no-op
        self.assertFalse(dispatch_alert("trigger_crossed", payload, telegram_token="", telegram_chat_id="", webhook_url=""))

        # Configured -> sends once, deduplicates second call
        with patch("tools.alert_dispatcher._post_json", return_value=True) as mock_post:
            ok1 = dispatch_alert("trigger_crossed", payload, webhook_url="https://example.invalid/hook", async_send=False)
            ok2 = dispatch_alert("trigger_crossed", payload, webhook_url="https://example.invalid/hook", async_send=False)
            self.assertTrue(ok1)
            self.assertFalse(ok2)
            self.assertEqual(mock_post.call_count, 1)

    def test_trade_journal_lifecycle_and_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "journal.db")
            tj = TradeJournal(db_path=db_path)

            t1 = tj.open_trade(
                symbol="HDFCBANK",
                entry_price=1600.0,
                stop_loss=1520.0,
                target_price=1760.0,
                quantity=10,
                avg_turnover_cr=200.0,
                strategy="5D_SWING",
            )
            self.assertEqual(t1["status"], "OPEN")
            self.assertEqual(t1["cost_pct"], 0.31)

            closed = tj.close_trade(t1["id"], exit_price=1760.0, notes="Target hit")
            self.assertEqual(closed["status"], "CLOSED")
            self.assertEqual(closed["gross_pnl_rs"], 1600.0)
            self.assertLess(closed["net_pnl_rs"], 1600.0)   # Net of NSE costs
            self.assertGreater(closed["r_multiple"], 1.9)

            summary = tj.summary()
            self.assertEqual(summary["closed_count"], 1)
            self.assertEqual(summary["win_rate_pct"], 100.0)
            self.assertGreater(summary["total_net_pnl_rs"], 1500.0)

    def test_nse_microstructure_parsers_and_sector_rs(self):
        fii = parse_fii_dii_payload([
            {"category": "FII/FPI", "date": "19-Dec-2026", "netValue": "1,250.50"},
            {"category": "DII", "date": "19-Dec-2026", "netValue": "450.25"},
        ])
        self.assertEqual(fii["fii_net_cr"], 1250.5)
        self.assertEqual(fii["dii_net_cr"], 450.25)
        self.assertEqual(fii["regime"], "STRONG_INFLOW")

        oc = parse_option_chain_summary({
            "filtered": {
                "data": [
                    {"strikePrice": 100, "CE": {"openInterest": 1000}, "PE": {"openInterest": 2000}},
                    {"strikePrice": 110, "CE": {"openInterest": 1500}, "PE": {"openInterest": 1500}},
                ]
            }
        })
        self.assertEqual(oc["pcr_oi"], 1.4)
        self.assertEqual(oc["sentiment"], "BULLISH_PUT_WRITING")
        self.assertIn(oc["max_pain"], (100.0, 110.0))

        rs = compute_sector_relative_strength([100.0, 105.0, 120.0], [100.0, 102.0, 105.0], lookback=2)
        self.assertEqual(rs["stock_ret_pct"], 20.0)
        self.assertEqual(rs["sector_ret_pct"], 5.0)
        self.assertEqual(rs["sector_rs_alpha_pct"], 15.0)
        self.assertTrue(rs["leader"])


if __name__ == "__main__":
    unittest.main()
