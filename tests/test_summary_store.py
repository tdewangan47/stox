import os
import tempfile
import unittest

from storage.summary_store import ParquetSummaryStore, extract_summary_row


class TestParquetSummaryStore(unittest.TestCase):
    def test_upsert_and_query_filters(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pq_path = os.path.join(tmpdir, "stock_summaries.parquet")
            store = ParquetSummaryStore(pq_path)

            r1 = extract_summary_row(
                "RELIANCE",
                sym_meta={"symbol": "RELIANCE", "name": "Reliance Industries", "sector": "Energy", "tags": ["Nifty 100"], "universes": ["curated", "catalog"]},
                synth_res={"last_price": 1350.0, "structured_signal": {"action_verdict": "BUY", "confidence_rating": "HIGH"}},
            )
            r2 = extract_summary_row(
                "TCS",
                sym_meta={"symbol": "TCS", "name": "Tata Consultancy", "sector": "IT", "tags": ["Nifty 100"], "universes": ["catalog"]},
                synth_res={"last_price": 4100.0, "structured_signal": {"action_verdict": "HOLD", "confidence_rating": "MEDIUM"}},
            )
            store.upsert_summary(r1)
            store.upsert_summary(r2)

            self.assertTrue(store.ready)
            self.assertEqual(len(store.query_summaries(universe="catalog")), 2)
            self.assertEqual(len(store.query_summaries(universe="curated")), 1)
            buys = store.query_summaries(universe="catalog", verdict="BUY")
            self.assertEqual([b["symbol"] for b in buys], ["RELIANCE"])
            searched = store.query_summaries(universe="catalog", search="tata")
            self.assertEqual([s["symbol"] for s in searched], ["TCS"])


if __name__ == "__main__":
    unittest.main()
