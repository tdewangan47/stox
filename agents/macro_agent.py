"""
Global & Domestic Macro Agent.
Deterministic: converts live global & Indian macro indicators (S&P 500, Nasdaq, Brent, Brent-in-INR,
DXY, USD/INR, US 10Y, India VIX, Nifty 50/Midcap 150, plus local market breadth) into a
Bullish / Neutral / Bearish macro backdrop using explicit rules (tools/macro_tools.py).
"""

import threading
import time
from typing import Dict, Any, Optional, Tuple, Union

from tools.macro_tools import (
    GlobalMacroEngine,
    compute_macro_sentiment,
    compute_market_breadth,
    derive_brent_in_inr,
)
from storage.cache_manager import CacheManager


class GlobalMacroAgent:
    def __init__(self, macro_engine: Union[GlobalMacroEngine, CacheManager] = None):
        if isinstance(macro_engine, CacheManager):
            self.macro_engine = GlobalMacroEngine(cache_manager=macro_engine)
        else:
            self.macro_engine = macro_engine or GlobalMacroEngine()
        self.cache_manager = getattr(self.macro_engine, "cache_manager", None) or CacheManager()
        self._macro_lock = threading.Lock()
        self._macro_cache: Optional[Tuple[Any, ...]] = None
        self._macro_cache_ts: float = 0.0
        self._macro_ttl: float = 900.0

    def run(self, symbol: str) -> Dict[str, Any]:
        now = time.time()
        with self._macro_lock:
            cached = self._macro_cache if (now - self._macro_cache_ts) < self._macro_ttl else None

        if cached is not None:
            indicators, sentiment, breadth, data_status, summary = cached
        else:
            macro_res = self.macro_engine.fetch_macro_indicators()
            indicators = list(macro_res.get("indicators", []))

            brent_inr = derive_brent_in_inr(indicators)
            if brent_inr and not any(i.get("indicator") == "Brent Crude (INR)" for i in indicators):
                indicators.append(brent_inr)

            breadth = compute_market_breadth(self.cache_manager)
            if breadth and not any(i.get("indicator") == "Market Breadth (% > 50 DMA)" for i in indicators):
                indicators.append({
                    "indicator": "Market Breadth (% > 50 DMA)",
                    "value": breadth["pct_above_50dma"],
                    "unit": "%",
                    "category": "Domestic Breadth",
                    "pct_change": None,
                    "summary": f"{breadth['pct_above_50dma']:.1f}% of stocks > 50 DMA ({breadth['breadth_regime']})",
                })
                if breadth.get("pct_above_200dma") is not None:
                    indicators.append({
                        "indicator": "Market Breadth (% > 200 DMA)",
                        "value": breadth["pct_above_200dma"],
                        "unit": "%",
                        "category": "Domestic Breadth",
                        "pct_change": None,
                        "summary": f"{breadth['pct_above_200dma']:.1f}% of stocks > 200 DMA",
                    })

            sentiment = compute_macro_sentiment(indicators)
            data_status = macro_res.get("status", "unavailable")
            summary = sentiment["summary"]
            if data_status == "stale" and sentiment["available"]:
                summary += " (Some readings are from older cached data.)"

            with self._macro_lock:
                self._macro_cache = (indicators, sentiment, breadth, data_status, summary)
                self._macro_cache_ts = time.time()

        indicators_copy = list(indicators)
        return {
            "agent_name": "Global Macro Agent",
            "symbol": symbol,
            "raw_macro": indicators_copy,
            "macro_sentiment": {
                "label": sentiment["label"],
                "score": sentiment["score"],
                "available": sentiment["available"],
                "data_status": data_status,
                "brent_inr": sentiment.get("brent_inr"),
                "breadth": breadth,
                "thresholds": sentiment.get("thresholds"),
                "indicators": indicators_copy,
            },
            "analysis": f"Global Macro Backdrop for {symbol}: {summary}",
        }
