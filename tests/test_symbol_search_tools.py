"""
Tests for tools/symbol_search_tools.py and symbols.json invariants:
  - Automatic deterministic sector, sub_sector, and tag resolution
  - Yahoo Finance industry mapping precedence (mocked)
  - Index membership tag preservation (Nifty 100 / Midcap 100)
  - Alphabetical insertion & count maintenance
  - No 'Watchlist' tag emission
  - Repo symbols.json structural integrity & sorting
"""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from config import SYMBOLS_FILE_PATH
from tools import symbol_search_tools as sst


class TestSymbolSearchAndAdd(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.symbols_path = os.path.join(self.tmpdir.name, "symbols.json")
        self.db_path = os.path.join(self.tmpdir.name, "cache.db")
        with open(self.symbols_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "description": "test universe",
                    "updated_at": "2026-12-01",
                    "symbols": [
                        {
                            "symbol": "ZEEL",
                            "name": "Zee Entertainment Enterprises Ltd.",
                            "sector": "Consumer & Retail",
                            "sub_sector": "Media & Broadcasting",
                            "exchange": "NSE",
                            "tags": ["Consumer & Retail", "Media & Broadcasting", "Consumption"],
                        },
                        {
                            "symbol": "ABB",
                            "name": "ABB India Limited",
                            "sector": "Capital Goods & Electricals",
                            "sub_sector": "Industrial Automation & Electrical Equipment",
                            "exchange": "NSE",
                            "tags": ["Nifty 100", "Capital Goods", "Ind Automation", "AI & Data Centres"],
                        },
                    ],
                    "count": 2,
                },
                f,
                indent=2,
            )

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_offline_auto_classification_for_jwl_and_sectors(self):
        cases = [
            ("JWL", "Jupiter Wagons Limited", "Indian Equities", "Capital Goods", "Railway Wagons & Rolling Stock", "Infra Buildout"),
            ("TESTBANK", "Test Mercantile Bank Ltd.", "Indian Equities", "Banking & Financial Services", "Banking, NBFC & Financial Services", "Credit & Finance"),
            ("TESTPHARMA", "Test Bio Pharma Laboratories Ltd.", "", "Pharma & Healthcare", "Pharmaceuticals & Healthcare", "Healthcare & Pharma"),
            ("TESTSOFT", "Test Cloud Software Technologies Ltd.", "Indian Equities", "IT & Digital", "IT Services & Software", "Digital & AI"),
            ("TESTDEF", "Test Aerospace & Defence Systems Ltd.", "", "Aerospace & Defence", "Defence & Aerospace Systems", "Defence"),
            ("TESTSOLAR", "Test Solar Power Energy Ltd.", "", "Renewable Energy", "Solar, Wind & Clean Energy", "Renewables"),
            ("ZZZZUNKN", "Zzzz Holdings Pvt. Ltd.", "", "Other / diversified", "Diversified / Business Model-Specific", "Company Growth"),
        ]
        for sym, name, raw_sec, exp_sec, exp_sub, exp_theme in cases:
            with self.subTest(sym=sym):
                with patch.object(sst, "_lookup_index_membership", return_value=([], {"name": "", "sector": ""})):
                    res = sst.resolve_symbol_metadata(
                        sym, name=name, sector=raw_sec, db_path=self.db_path, allow_remote=False
                    )
                self.assertEqual(res["sector"], exp_sec)
                self.assertEqual(res["sub_sector"], exp_sub)
                self.assertIn(exp_theme, res["tags"])
                self.assertNotIn("Watchlist", res["tags"])
                for t in res["tags"]:
                    self.assertFalse(t.lower().endswith(" and"), f"Trailing 'and' in tag {t!r}")
                    self.assertFalse(t.endswith("&"), f"Trailing '&' in tag {t!r}")

    def test_yahoo_industry_mapping_takes_precedence(self):
        mock_yf = {
            "name": "Jupiter Wagons Limited",
            "sector": "Industrials",
            "industry": "Railroads",
            "summary": "",
        }
        with patch.object(sst, "_lookup_index_membership", return_value=([], {"name": "", "sector": ""})), \
             patch.object(sst, "_fetch_yahoo_symbol_metadata", return_value=mock_yf):
            res = sst.resolve_symbol_metadata("JWL", db_path=self.db_path, allow_remote=True)
        self.assertEqual(res["name"], "Jupiter Wagons Limited")
        self.assertEqual(res["sector"], "Capital Goods")
        self.assertEqual(res["sub_sector"], "Railway Wagons & Rolling Stock")
        self.assertEqual(res["tags"], ["Capital Goods", "Railway Wagons", "Infra Buildout"])

    def test_index_membership_tags_preserved(self):
        with patch.object(
            sst,
            "_lookup_index_membership",
            return_value=(["Midcap 100"], {"name": "Mazagon Dock Shipbuilders Limited", "sector": ""}),
        ):
            res = sst.resolve_symbol_metadata("MAZDOCK", db_path=self.db_path, allow_remote=False)
        self.assertEqual(res["tags"][0], "Midcap 100")
        self.assertEqual(res["sector"], "Aerospace & Defence")
        self.assertNotIn("Watchlist", res["tags"])

    def test_add_inserts_alphabetically_and_updates_count(self):
        with patch.object(sst, "_lookup_index_membership", return_value=([], {"name": "", "sector": ""})):
            # Insert at middle ('JWL'), start ('AAACORP'), and end ('ZZZZCORP')
            r1 = sst.add_symbol_to_json(
                "JWL", name="Jupiter Wagons Limited", sector="Indian Equities",
                symbols_file=self.symbols_path, db_path=self.db_path, allow_remote=False,
            )
            r2 = sst.add_symbol_to_json(
                "AAACORP", name="AAA Pharma Labs Ltd", sector="",
                symbols_file=self.symbols_path, db_path=self.db_path, allow_remote=False,
            )
            r3 = sst.add_symbol_to_json(
                "ZZZZCORP", name="ZZZZ Software Systems Ltd", sector="",
                symbols_file=self.symbols_path, db_path=self.db_path, allow_remote=False,
            )

        self.assertEqual(r1["status"], "added")
        self.assertEqual(r1["sector"], "Capital Goods")
        self.assertEqual(r1["sub_sector"], "Railway Wagons & Rolling Stock")
        self.assertEqual(r2["status"], "added")
        self.assertEqual(r3["status"], "added")

        with open(self.symbols_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        syms = [s["symbol"] for s in saved["symbols"]]
        self.assertEqual(syms, ["AAACORP", "ABB", "JWL", "ZEEL", "ZZZZCORP"])
        self.assertEqual(saved["count"], 5)

    def test_explicit_sector_sub_sector_and_tags_respected(self):
        with patch.object(sst, "_lookup_index_membership", return_value=([], {"name": "", "sector": ""})):
            res = sst.add_symbol_to_json(
                "CUSTOMX",
                name="Custom X Corp",
                sector="Precision Engineering",
                sub_sector="Custom Robotics",
                tags=["Precision Engg", "Custom Robotics", "Capex & Automation"],
                symbols_file=self.symbols_path,
                db_path=self.db_path,
                allow_remote=False,
            )
        self.assertEqual(res["status"], "added")
        self.assertEqual(res["sector"], "Precision Engineering")
        self.assertEqual(res["sub_sector"], "Custom Robotics")
        self.assertEqual(res["tags"], ["Precision Engg", "Custom Robotics", "Capex & Automation"])

    def test_readding_existing_symbol_does_not_add_watchlist_tag(self):
        res = sst.add_symbol_to_json(
            "ABB", symbols_file=self.symbols_path, db_path=self.db_path, allow_remote=False
        )
        self.assertEqual(res["status"], "exists")
        with open(self.symbols_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        abb = next(s for s in saved["symbols"] if s["symbol"] == "ABB")
        self.assertNotIn("Watchlist", abb["tags"])

    def test_remove_symbol_keeps_sorted_and_updates_count(self):
        res = sst.remove_symbol_from_json("ZEEL", symbols_file=self.symbols_path, db_path=self.db_path)
        self.assertEqual(res["status"], "removed")
        self.assertEqual(res["total_symbols"], 1)
        with open(self.symbols_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual([s["symbol"] for s in saved["symbols"]], ["ABB"])
        self.assertEqual(saved["count"], 1)

    def test_repo_symbols_json_integrity_and_ordering(self):
        # Verify default active universe file (symbols_nse_catalog.json) is valid, sorted, and count-consistent
        with open(SYMBOLS_FILE_PATH, "r", encoding="utf-8") as f:
            active_data = json.load(f)
        active_syms = active_data["symbols"]
        active_names = [str(s["symbol"]).upper().strip() for s in active_syms]
        self.assertEqual(active_names, sorted(active_names), "SYMBOLS_FILE_PATH must stay strictly sorted by symbol")
        self.assertEqual(active_data.get("count"), len(active_syms), "SYMBOLS_FILE_PATH count must match len(symbols)")

        # Verify curated symbols.json metadata integrity
        curated_path = os.path.join(os.path.dirname(SYMBOLS_FILE_PATH), "symbols.json")
        with open(curated_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        syms = data["symbols"]
        sym_names = [str(s["symbol"]).upper().strip() for s in syms]
        self.assertEqual(sym_names, sorted(sym_names), "symbols.json must stay strictly sorted by symbol")
        self.assertEqual(data.get("count"), len(syms), "symbols.json count must match len(symbols)")

        for entry in syms:
            sym = entry["symbol"]
            self.assertTrue(entry.get("sector"), f"{sym} missing sector")
            self.assertNotEqual(entry["sector"], "Indian Equities", f"{sym} has generic 'Indian Equities' sector")
            self.assertTrue(entry.get("sub_sector"), f"{sym} missing sub_sector")
            tags = entry.get("tags") or []
            self.assertGreater(len(tags), 0, f"{sym} has empty tags")
            self.assertNotIn("Watchlist", tags, f"{sym} should not contain 'Watchlist' tag")

        jwl = next(s for s in syms if s["symbol"] == "JWL")
        self.assertEqual(jwl["sector"], "Capital Goods")
        self.assertEqual(jwl["sub_sector"], "Railway Wagons & Rolling Stock")
        self.assertEqual(jwl["tags"], ["Capital Goods", "Railway Wagons", "Infra Buildout"])


if __name__ == "__main__":
    unittest.main()
