"""
Tests for GIFT Nifty, Nifty Bank, and expanded top-banner macro indicators in tools/macro_tools.py.
"""

import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from storage.cache_manager import CacheManager
from tools import macro_tools as mt


class TestMacroBannerIndicators(unittest.TestCase):
    def test_macro_tickers_and_banner_order_include_key_indices(self):
        for expected in (
            "Nifty 50",
            "Nifty Bank",
            "Sensex",
            "India VIX",
            "Nifty Midcap 100",
            "Nifty IT",
            "S&P 500",
            "Nasdaq",
            "Dow Jones",
            "US VIX",
            "Nikkei 225",
            "USD / INR (Rupee)",
            "US Dollar Index (DXY)",
            "US 10Y Treasury Yield",
            "Brent Crude Oil",
            "Gold Futures",
            "Silver Futures",
            "WTI Crude Oil",
        ):
            self.assertIn(expected, mt.MACRO_TICKERS)

        self.assertEqual(
            mt.BANNER_INDICATOR_ORDER[:4],
            ["GIFT Nifty", "Nifty 50", "Nifty Bank", "Sensex"],
        )

    def test_parse_gift_nifty_payload_tradingview_and_moneycontrol(self):
        tv_payload = {"data": [{"s": "NSEIX:NIFTY1!", "d": [25812.5, 0.45, 115.25]}]}
        res_tv = mt.parse_gift_nifty_payload(tv_payload)
        self.assertIsNotNone(res_tv)
        self.assertEqual(res_tv["indicator"], "GIFT Nifty")
        self.assertEqual(res_tv["value"], 25812.5)
        self.assertEqual(res_tv["unit"], "pts")
        self.assertEqual(res_tv["category"], "Domestic Equities")
        self.assertEqual(res_tv["pct_change"], 0.45)

        mc_payload = {
            "data": {
                "pricecurrent": "25,790.00",
                "pricepercentchange": "-0.18",
                "previousclose": "25836.50",
            }
        }
        res_mc = mt.parse_gift_nifty_payload(mc_payload)
        self.assertIsNotNone(res_mc)
        self.assertEqual(res_mc["value"], 25790.0)
        self.assertEqual(res_mc["pct_change"], -0.18)

        # Derives pct_change from previousclose if pricepercentchange is absent
        mc_derived = {"data": {"pricecurrent": "25250.0", "previousclose": "25000.0"}}
        res_der = mt.parse_gift_nifty_payload(mc_derived)
        self.assertIsNotNone(res_der)
        self.assertEqual(res_der["pct_change"], 1.0)

        # Invalid/empty payloads return None without inventing defaults
        self.assertIsNone(mt.parse_gift_nifty_payload(None))
        self.assertIsNone(mt.parse_gift_nifty_payload({}))
        self.assertIsNone(mt.parse_gift_nifty_payload({"data": []}))
        self.assertIsNone(mt.parse_gift_nifty_payload({"data": {"pricecurrent": "0"}}))

    def test_fetch_one_supports_fallback_ticker_tuples(self):
        calls = []

        class _FakeTicker:
            def __init__(self, sym):
                self.sym = sym

            def history(self, period="1mo", timeout=10):
                calls.append(self.sym)
                if self.sym == "^BAD1":
                    return pd.DataFrame()
                return pd.DataFrame({"Close": [20000.0, 20200.0]})

        with patch("yfinance.Ticker", side_effect=_FakeTicker):
            res = mt._fetch_one("Nifty Midcap 100", (("^BAD1", "^CRSMID"), "pts", "Domestic Equities"))

        self.assertEqual(calls, ["^BAD1", "^CRSMID"])
        self.assertIsNotNone(res)
        self.assertEqual(res["indicator"], "Nifty Midcap 100")
        self.assertEqual(res["value"], 20200.0)
        self.assertEqual(res["pct_change"], 1.0)

    def test_sort_macro_indicators_canonical_order_and_dedupe(self):
        items = [
            {"indicator": "Gold Futures", "value": 2650.0, "unit": "USD", "pct_change": 0.2},
            {"indicator": "Nifty Bank", "value": 52100.0, "unit": "pts", "pct_change": 0.8},
            {"indicator": "S&P 500", "value": 6050.0, "unit": "pts", "pct_change": 0.1},
            {"indicator": "GIFT Nifty", "value": 25800.0, "unit": "pts", "pct_change": 0.35},
            {"indicator": "Nifty Bank", "value": 52000.0, "unit": "pts", "pct_change": 0.6},
            {"indicator": "FII Net Flow (Rs Cr)", "value": 1250.0, "unit": "Rs Cr", "pct_change": None},
            {"indicator": "Nifty 50", "value": 25750.0, "unit": "pts", "pct_change": 0.4},
        ]
        ordered = mt.sort_macro_indicators(items)
        self.assertEqual(
            [x["indicator"] for x in ordered],
            ["GIFT Nifty", "Nifty 50", "Nifty Bank", "S&P 500", "Gold Futures", "FII Net Flow (Rs Cr)"],
        )
        self.assertEqual(ordered[0]["category"], "Domestic Equities")
        self.assertEqual(ordered[2]["value"], 52100.0)  # deduplicated keeping first

    def test_global_macro_engine_includes_gift_nifty_and_new_tickers(self):
        with tempfile.TemporaryDirectory() as d:
            cm = CacheManager(db_path=os.path.join(d, "macro.db"))
            engine = mt.GlobalMacroEngine(cache_manager=cm)

            def _fake_fetch_one(name, meta):
                return {
                    "indicator": name,
                    "value": 100.0,
                    "unit": meta[1],
                    "category": meta[2],
                    "pct_change": 0.5,
                    "summary": f"{name} ok",
                }

            fake_gift = {
                "indicator": "GIFT Nifty",
                "value": 25850.0,
                "unit": "pts",
                "category": "Domestic Equities",
                "pct_change": 0.42,
                "summary": "Trading at 25,850.00 (+0.42%)",
            }

            mt.GlobalMacroEngine._last_attempt = 0.0
            with patch.object(mt, "_fetch_one", side_effect=_fake_fetch_one), \
                 patch.object(mt, "fetch_gift_nifty", return_value=fake_gift), \
                 patch.object(mt, "fetch_fii_dii_flows", return_value=None):
                res = engine.fetch_macro_indicators(max_age_hours=0)

            self.assertEqual(res["status"], "success")
            names = [it["indicator"] for it in res["indicators"]]
            self.assertEqual(names[0], "GIFT Nifty")
            self.assertIn("Nifty Bank", names)
            self.assertIn("Sensex", names)
            self.assertIn("Nifty IT", names)
            self.assertIn("Dow Jones", names)
            self.assertIn("US VIX", names)
            self.assertIn("Silver Futures", names)


if __name__ == "__main__":
    unittest.main()
