"""
Technical Analysis Engine.
Computes Moving Averages (20, 50, 200), RSI (14), MACD, Bollinger Bands,
Support/Resistance levels, and detects advanced chart patterns:
- Head and Shoulders & Inverse Head and Shoulders
- Bollinger Band Squeeze, %B expansion, and mean-reversion bounces
- Saucer Pattern (Rounding Bottom / Accumulation Bowl)
- Double Bottom (W) & Double Top (M) formations.
"""

import pandas as pd
import numpy as np
from typing import Dict, Any, List, Optional

from tools.historical_data_tools import HistoricalDataEngine
from storage.cache_manager import CacheManager
from tools.pattern_engine import QuantitativePatternEngine
from tools.indicators import (
    wilder_rsi,
    wilder_atr,
    wilder_adx,
    mansfield_relative_strength,
    compute_weekly_trend,
    compute_smc_bundle,
)


def _safe_float(value, decimals: int = 2):
    """Convert a value to float, returning None for NaN/Inf (which are invalid JSON)."""
    try:
        v = float(value)
        if v != v or v == float('inf') or v == float('-inf'):  # NaN or Inf check
            return None
        return round(v, decimals) if decimals >= 0 else v
    except (TypeError, ValueError):
        return None


class TechnicalAnalysisEngine:
    def __init__(self, rag_engine: Optional[HistoricalDataEngine] = None, cache_manager: Optional[CacheManager] = None, pattern_engine: Optional[QuantitativePatternEngine] = None):
        self.rag_engine = rag_engine or HistoricalDataEngine(cache_manager=cache_manager)
        self.pattern_engine = pattern_engine or QuantitativePatternEngine()

    def _compute_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """Computes technical indicator series over candles dataframe."""
        df = df.copy()
        close = df['CLOSE_PRICE']

        # Moving Averages
        df['EMA_5'] = close.ewm(span=5, adjust=False).mean()
        df['EMA_13'] = close.ewm(span=13, adjust=False).mean()
        df['EMA_26'] = close.ewm(span=26, adjust=False).mean()
        df['SMA_20'] = close.rolling(window=20).mean()
        df['EMA_20'] = close.ewm(span=20, adjust=False).mean()
        df['SMA_50'] = close.rolling(window=50).mean()
        df['SMA_200'] = close.rolling(window=200, min_periods=200).mean()
        df['SMA_50_SLOPE'] = (df['SMA_50'] - df['SMA_50'].shift(10)) / df['SMA_50'].shift(10).replace(0, 1) * 100

        # Volume MA & RVOL
        vol = df['VOLUME'] if 'VOLUME' in df else pd.Series(1, index=df.index)
        vol_ma20 = vol.rolling(window=20).mean()
        df['RVOL'] = vol / (vol_ma20 + 1e-5)

        # 20-day Up/Down Volume Ratio (William O'Neil / CANSLIM institutional accumulation standard)
        diff_close = close.diff()
        up_vol = vol.where(diff_close > 0, 0.0)
        down_vol = vol.where(diff_close < 0, 0.0)
        sum_up_20 = up_vol.rolling(window=20).sum()
        sum_down_20 = down_vol.rolling(window=20).sum()
        df['UP_DOWN_VOL_RATIO_20'] = np.where(sum_down_20 > 0, sum_up_20 / (sum_down_20 + 1e-5), 1.0)

        # Structural Support & Resistance Lookbacks (Multi-week Swings)
        high_s = df['HIGH_PRICE'] if 'HIGH_PRICE' in df else close
        low_s = df['LOW_PRICE'] if 'LOW_PRICE' in df else close
        df['SWING_HIGH_20'] = high_s.rolling(window=20).max()
        df['SWING_LOW_20'] = low_s.rolling(window=20).min()
        df['SWING_HIGH_60'] = high_s.rolling(window=60).max() if len(df) >= 60 else high_s.rolling(window=len(df)).max()
        df['SWING_LOW_60'] = low_s.rolling(window=60).min() if len(df) >= 60 else low_s.rolling(window=len(df)).min()

        # 52-Week High & Low and Proximity Percentage
        w52_len = min(250, len(df))
        df['HIGH_52W'] = high_s.rolling(window=w52_len).max()
        df['LOW_52W'] = low_s.rolling(window=w52_len).min()
        df['PCT_FROM_52W_HIGH'] = (close - df['HIGH_52W']) / np.where(df['HIGH_52W'] > 0, df['HIGH_52W'], 1.0) * 100

        # Average True Range (ATR 14) & ADX (14) — standardized Wilder smoothing
        if 'HIGH_PRICE' in df and 'LOW_PRICE' in df:
            df['ATR_14'] = wilder_atr(df['HIGH_PRICE'], df['LOW_PRICE'], close, 14)
            adx_df = wilder_adx(df['HIGH_PRICE'], df['LOW_PRICE'], close, 14)
            df['ADX_14'] = adx_df['ADX_14']
            df['PLUS_DI_14'] = adx_df['PLUS_DI_14']
            df['MINUS_DI_14'] = adx_df['MINUS_DI_14']
        else:
            df['ATR_14'] = close * 0.025
            df['ADX_14'] = np.nan
            df['PLUS_DI_14'] = np.nan
            df['MINUS_DI_14'] = np.nan

        # RSI (14), Wilder smoothing (the definition charting platforms use)
        df['RSI_14'] = wilder_rsi(close, 14)

        # MACD (12, 26, 9)
        ema_12 = close.ewm(span=12, adjust=False).mean()
        ema_26 = close.ewm(span=26, adjust=False).mean()
        df['MACD'] = ema_12 - ema_26
        df['MACD_SIGNAL'] = df['MACD'].ewm(span=9, adjust=False).mean()
        df['MACD_HIST'] = df['MACD'] - df['MACD_SIGNAL']

        # Bollinger Bands (20, 2)
        std_20 = close.rolling(window=20).std()
        df['BB_UPPER'] = df['SMA_20'] + (std_20 * 2)
        df['BB_LOWER'] = df['SMA_20'] - (std_20 * 2)
        df['BB_WIDTH'] = (df['BB_UPPER'] - df['BB_LOWER']) / np.where(df['SMA_20'] > 0, df['SMA_20'], 1.0)
        denom = np.where((df['BB_UPPER'] - df['BB_LOWER']) > 0, (df['BB_UPPER'] - df['BB_LOWER']), 1e-6)
        df['BB_PCT_B'] = (close - df['BB_LOWER']) / denom

        return df

    def detect_chart_patterns(self, df: pd.DataFrame) -> List[Dict[str, Any]]:
        """
        Detects comprehensive quantitative chart patterns:
        - Cup and Handle (William O'Neil / CANSLIM standard)
        - Saucer Pattern (Rounding Bottom / Accumulation Bowl via Quadratic Regression)
        - Head & Shoulders and Inverse Head & Shoulders (Neckline Regression)
        - John Carter's TTM Bollinger/Keltner Squeeze & Breakouts
        - Wyckoff Accumulation Spring (Phase C) & Upthrust (UTAD)
        - Bull Flag & Bear Flag (High-Tight Impulse continuations)
        - Multi-Pivot Quantitative RSI Divergence (Bullish & Bearish)
        - Harmonic Gartley & Bat (Bullish & Bearish PRZ Fibonacci Geometry)
        - Ascending & Descending Triangles
        - Double Bottom (W-Pattern) & Double Top (M-Pattern)
        - Candlestick Reversals (Morning/Evening Star, Bullish/Bearish Engulfing with Volume)
        - Bollinger Band Expansion & Mean Reversion Piercings
        """
        if df.empty or len(df) < 15:
            return []

        # 1. Run Quantitative Pattern Engine (mathematically verified swing & curve patterns)
        try:
            quant_patterns = self.pattern_engine.scan_all_patterns(df)
        except Exception:
            quant_patterns = []

        patterns = list(quant_patterns)
        seen_names = {p["name"].split(" (")[0] for p in patterns}

        # 2. Bollinger Band expansion & piercing signals
        if 'BB_WIDTH' in df and 'BB_PCT_B' in df:
            bandwidth = df['BB_WIDTH'].dropna().values
            pct_b = float(df['BB_PCT_B'].iloc[-1])
            curr_bw = float(df['BB_WIDTH'].iloc[-1])
            bb_upper_val = float(df['BB_UPPER'].iloc[-1])
            bb_lower_val = float(df['BB_LOWER'].iloc[-1])

            lookback_bw = min(60, len(bandwidth))
            if lookback_bw > 10:
                recent_bw = bandwidth[-lookback_bw:]
                bw_percentile = float((recent_bw < curr_bw).sum() / len(recent_bw) * 100)

                if "TTM Bollinger Squeeze" not in seen_names and bw_percentile <= 18:
                    entry_px = round(float(df['CLOSE_PRICE'].iloc[-1]), 2)
                    tgt_px = round(bb_upper_val, 2)
                    sl_px = round(bb_lower_val, 2)
                    risk_px = entry_px - sl_px
                    reward_px = tgt_px - entry_px
                    rr_val = round(reward_px / risk_px, 2) if (risk_px > 0 and reward_px > 0) else 0.0
                    patterns.append({
                        "name": "Bollinger Band Squeeze",
                        "category": "Volatility Breakout",
                        "type": "Breakout Watch",
                        "direction": "Neutral / Expansion Imminent",
                        "quality_score": 82,
                        "significance": "High",
                        "confidence": "High",
                        "status": "Energy Compression",
                        "entry_trigger": entry_px,
                        "target_price": tgt_px,
                        "stop_loss": sl_px,
                        "risk_reward_ratio": rr_val,
                        "description": f"Volatility compression (BandWidth at {bw_percentile:.0f}th percentile). Coiled energy signals sharp directional breakout imminent.",
                        "metrics": {"bandwidth": round(curr_bw, 4), "percentile": round(bw_percentile, 1), "target": tgt_px}
                    })
                elif pct_b >= 0.98 and "Bollinger Upper Band Walk" not in seen_names:
                    entry_px = round(float(df['CLOSE_PRICE'].iloc[-1]), 2)
                    tgt_px = round(bb_upper_val * 1.03, 2)
                    sl_px = round(float(df['SMA_20'].iloc[-1]), 2) if 'SMA_20' in df else round(bb_lower_val, 2)
                    risk_px = entry_px - sl_px
                    reward_px = tgt_px - entry_px
                    rr_val = round(reward_px / risk_px, 2) if (risk_px > 0 and reward_px > 0) else 0.0
                    patterns.append({
                        "name": "Bollinger Upper Band Walk",
                        "category": "Trend Continuation",
                        "type": "Bullish Expansion",
                        "direction": "Bullish",
                        "quality_score": 80,
                        "significance": "Medium",
                        "confidence": "Medium",
                        "status": "Trending Along Band",
                        "entry_trigger": entry_px,
                        "target_price": tgt_px,
                        "stop_loss": sl_px,
                        "risk_reward_ratio": rr_val,
                        "description": f"Price pushing upper Bollinger Band (%B: {pct_b:.2f}, Upper: Rs.{bb_upper_val:.2f}). Strong bullish trend expansion.",
                        "metrics": {"pct_b": round(pct_b, 2), "upper_band": round(bb_upper_val, 2)}
                    })
                elif pct_b <= 0.05 and "Bollinger Lower Band Piercing" not in seen_names:
                    entry_px = round(float(df['CLOSE_PRICE'].iloc[-1]), 2)
                    tgt_px = round(float(df['SMA_20'].iloc[-1]), 2) if 'SMA_20' in df else round(bb_upper_val, 2)
                    sl_px = round(bb_lower_val * 0.98, 2)
                    risk_px = entry_px - sl_px
                    reward_px = tgt_px - entry_px
                    rr_val = round(reward_px / risk_px, 2) if (risk_px > 0 and reward_px > 0) else 0.0
                    patterns.append({
                        "name": "Bollinger Lower Band Piercing",
                        "category": "Mean Reversion",
                        "type": "Oversold Reversal",
                        "direction": "Bullish Reversal Watch",
                        "quality_score": 79,
                        "significance": "Medium",
                        "confidence": "Medium",
                        "status": "Testing Lower Band",
                        "entry_trigger": entry_px,
                        "target_price": tgt_px,
                        "stop_loss": sl_px,
                        "risk_reward_ratio": rr_val,
                        "description": f"Price testing lower Bollinger Band (%B: {pct_b:.2f}, Lower: Rs.{bb_lower_val:.2f}). Mean-reversion bounce opportunity.",
                        "metrics": {"pct_b": round(pct_b, 2), "lower_band": round(bb_lower_val, 2)}
                    })

        # Ensure all patterns conform to schema with defaults
        for p in patterns:
            score = p.get("quality_score", 75)
            if "significance" not in p:
                p["significance"] = "High" if score >= 80 else "Medium"
            if "confidence" not in p:
                p["confidence"] = "High" if score >= 80 else "Medium"
            if "metrics" not in p:
                p["metrics"] = {
                    "target": p.get("target_price"),
                    "stop_loss": p.get("stop_loss"),
                    "quality_score": score
                }

        # Sort by quality score descending
        patterns.sort(key=lambda x: x.get("quality_score", 0), reverse=True)
        return patterns

    def analyze_symbol(self, symbol: str) -> Dict[str, Any]:
        """Calculates key technical metrics and detects chart patterns for a stock symbol."""
        df = self.rag_engine.load_symbol_history(symbol)
        if df.empty or len(df) < 20:
            return {
                "symbol": symbol,
                "status": "Insufficient historical data for technical analysis.",
                "detected_patterns": [],
                "technical_signals": []
            }

        df = self._compute_indicators(df)

        latest = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else latest
        pivot = (prev['HIGH_PRICE'] + prev['LOW_PRICE'] + prev['CLOSE_PRICE']) / 3.0
        r1 = (2 * pivot) - prev['LOW_PRICE']
        s1 = (2 * pivot) - prev['HIGH_PRICE']
        r2 = pivot + (prev['HIGH_PRICE'] - prev['LOW_PRICE'])
        s2 = pivot - (prev['HIGH_PRICE'] - prev['LOW_PRICE'])

        latest_close = _safe_float(latest['CLOSE_PRICE'])
        prev_close = _safe_float(prev['CLOSE_PRICE'])
        day_change_pct = (
            round(((latest_close - prev_close) / prev_close) * 100.0, 2)
            if (latest_close is not None and prev_close and prev_close > 0 and len(df) > 1)
            else None
        )
        def _or_default(val, default):
            return default if val is None else val

        rsi_val = _or_default(_safe_float(latest['RSI_14']), 50.0)
        macd_val = _or_default(_safe_float(latest['MACD']), 0.0)
        macd_sig = _or_default(_safe_float(latest['MACD_SIGNAL']), 0.0)
        sma_20_val = _or_default(_safe_float(latest['SMA_20']), latest_close)
        sma_50_val = _or_default(_safe_float(latest['SMA_50']), latest_close)
        sma_200_val = _safe_float(latest['SMA_200'])
        bb_upper = _or_default(_safe_float(latest['BB_UPPER']), latest_close)
        bb_lower = _or_default(_safe_float(latest['BB_LOWER']), latest_close)
        bb_width = _or_default(_safe_float(latest['BB_WIDTH'], 4), 0.0)
        bb_pct_b = _or_default(_safe_float(latest['BB_PCT_B']), 0.5)

        # Detect advanced patterns
        patterns = self.detect_chart_patterns(df)

        ema_20_val = _or_default(_safe_float(latest.get('EMA_20', sma_20_val)), latest_close)
        sma_50_slope = _or_default(_safe_float(latest.get('SMA_50_SLOPE', 0.0)), 0.0)
        atr_14_val = _or_default(_safe_float(latest.get('ATR_14', latest_close * 0.025)), latest_close * 0.025)
        rvol_val = _or_default(_safe_float(latest.get('RVOL', 1.0)), 1.0)
        ud_vol_ratio = _or_default(_safe_float(latest.get('UP_DOWN_VOL_RATIO_20', 1.0)), 1.0)

        swing_h20 = _or_default(_safe_float(latest.get('SWING_HIGH_20', r1)), r1)
        swing_l20 = _or_default(_safe_float(latest.get('SWING_LOW_20', s1)), s1)
        swing_h60 = _or_default(_safe_float(latest.get('SWING_HIGH_60', r2)), r2)
        swing_l60 = _or_default(_safe_float(latest.get('SWING_LOW_60', s2)), s2)
        h_52w = _or_default(_safe_float(latest.get('HIGH_52W', swing_h60)), swing_h60)
        l_52w = _or_default(_safe_float(latest.get('LOW_52W', swing_l60)), swing_l60)
        pct_52w = _or_default(_safe_float(latest.get('PCT_FROM_52W_HIGH', 0.0)), 0.0)

        # ADX (14) trend strength
        adx_14 = _safe_float(latest.get('ADX_14'))
        plus_di_14 = _safe_float(latest.get('PLUS_DI_14'))
        minus_di_14 = _safe_float(latest.get('MINUS_DI_14'))
        if adx_14 is None:
            trend_strength = None
        elif adx_14 >= 25.0:
            trend_strength = "Strong Trend"
        elif adx_14 >= 20.0:
            trend_strength = "Developing Trend"
        else:
            trend_strength = "Sideways / Choppy"

        # Weekly multi-timeframe trend alignment
        weekly_info = compute_weekly_trend(df)
        weekly_trend = weekly_info.get("weekly_trend")
        weekly_ema_10 = weekly_info.get("weekly_ema_10")
        weekly_ema_30 = weekly_info.get("weekly_ema_30")
        mtf_aligned: Optional[bool] = None
        if weekly_trend in ("Bullish", "Bearish") and latest_close and sma_50_val:
            mtf_aligned = bool(
                (latest_close > sma_50_val and weekly_trend == "Bullish")
                or (latest_close < sma_50_val and weekly_trend == "Bearish")
            )

        # Mansfield Relative Strength vs Nifty 50 (^NSEI) from cache (never forces blocking network calls)
        bench_df = pd.DataFrame()
        if hasattr(self.rag_engine, "load_benchmark_history"):
            bench_df = self.rag_engine.load_benchmark_history("^NSEI", limit_days=500, allow_fetch=False)
        rs_info = mansfield_relative_strength(df, bench_df)
        mansfield_rs = rs_info.get("mansfield_rs")
        rs_63d_alpha_pct = rs_info.get("rs_63d_alpha_pct")
        rs_rating = rs_info.get("rs_rating")

        # NSE Delivery % telemetry (populated when delivery columns exist and are non-null)
        delivery_pct: Optional[float] = None
        delivery_pct_20d_avg: Optional[float] = None
        delivery_ratio: Optional[float] = None
        delivery_conviction: Optional[str] = None
        if "DELIVERY_PCT" in df.columns:
            deliv_s = pd.to_numeric(df["DELIVERY_PCT"], errors="coerce").dropna()
            if not deliv_s.empty:
                delivery_pct = _safe_float(deliv_s.iloc[-1])
                delivery_pct_20d_avg = _safe_float(deliv_s.tail(20).mean())
                if delivery_pct is not None and delivery_pct_20d_avg and delivery_pct_20d_avg > 0:
                    delivery_ratio = _safe_float(delivery_pct / delivery_pct_20d_avg, 2)
                if delivery_pct is not None:
                    if delivery_pct >= 55.0 or (delivery_ratio is not None and delivery_ratio >= 1.25):
                        delivery_conviction = "High Delivery Conviction"
                    elif delivery_pct < 25.0:
                        delivery_conviction = "Low Delivery Churn"
                    else:
                        delivery_conviction = "Normal Delivery"

        signals = []
        if latest_close > sma_50_val:
            slope_txt = " (Rising)" if sma_50_slope > 0.2 else (" (Declining)" if sma_50_slope < -0.2 else "")
            signals.append(f"Above 50-day SMA{slope_txt} (Short-term Bullish)")
        else:
            signals.append("Below 50-day SMA (Short-term Bearish)")

        if adx_14 is not None:
            signals.append(f"ADX(14) {adx_14:.1f} ({trend_strength})")

        if weekly_trend in ("Bullish", "Bearish"):
            mtf_tag = "MTF Aligned" if mtf_aligned else "MTF Divergent"
            signals.append(f"Weekly Trend {weekly_trend} ({mtf_tag})")

        if mansfield_rs is not None:
            signals.append(f"Mansfield RS vs Nifty {mansfield_rs:+.2f} ({rs_rating})")

        if delivery_pct is not None:
            signals.append(f"NSE Delivery {delivery_pct:.1f}% ({delivery_conviction})")

        if rvol_val >= 1.25:
            signals.append(f"Volume Surge (RVOL {rvol_val:.1f}x)")

        if ud_vol_ratio >= 1.25:
            signals.append(f"Institutional Accumulation (20d U/D Vol Ratio {ud_vol_ratio:.2f}x)")
        elif ud_vol_ratio <= 0.75:
            signals.append(f"Institutional Distribution (20d U/D Vol Ratio {ud_vol_ratio:.2f}x)")

        if pct_52w >= -5.0:
            signals.append(f"Near 52-Week High ({pct_52w:+.1f}% - Leader Relative Strength)")

        if sma_200_val is not None:
            if latest_close > sma_200_val:
                signals.append("Above 200-day SMA (Long-term Bullish Trend)")
            else:
                signals.append("Below 200-day SMA (Long-term Bearish Trend)")

        if rsi_val > 70:
            signals.append("RSI Overbought (>70)")
        elif rsi_val < 30:
            signals.append("RSI Oversold (<30)")
        else:
            signals.append(f"RSI Neutral ({round(rsi_val, 1)})")

        if macd_val > macd_sig:
            signals.append("MACD Bullish Crossover")
        else:
            signals.append("MACD Bearish Crossover")

        for p in patterns:
            signals.append(f"Pattern: {p['name']} ({p['type']})")

        # Institutional / Smart Money Concepts (EMA Stack, VWAP, Volume Profile, Order Flow, FVG, Liquidity Sweep, S&D)
        smc = compute_smc_bundle(df)
        if smc["liquidity_sweep"]["signal"] != "NONE":
            signals.append(f"SMC: {smc['liquidity_sweep']['signal'].replace('_', ' ').title()} @ {smc['liquidity_sweep']['swept_level']}")
        if smc["supply_demand"]["in_zone"] != "NONE":
            signals.append(f"SMC: {smc['supply_demand']['in_zone'].replace('_', ' ').title()}")
        if smc["order_flow"]["absorption"] != "NONE":
            signals.append(f"Order Flow: {smc['order_flow']['absorption'].replace('_', ' ').title()}")

        return {
            "symbol": symbol,
            "last_price": latest_close,
            "day_change_pct": _safe_float(day_change_pct),
            "ema_9": smc["ema_stack"]["ema_9"],
            "ema_20": _safe_float(ema_20_val),
            "ema_21": smc["ema_stack"]["ema_21"],
            "ema_50": smc["ema_stack"]["ema_50"],
            "ema_200": smc["ema_stack"]["ema_200"],
            "ema_alignment": smc["ema_stack"]["alignment"],
            "vwap": smc["vwap"]["vwap"],
            "vwap_position": smc["vwap"]["position"],
            "vp_poc": smc["volume_profile"]["poc"],
            "vp_vah": smc["volume_profile"]["vah"],
            "vp_val": smc["volume_profile"]["val"],
            "smc_score": smc["smc_score"],
            "smc_bias": smc["smc_bias"],
            "smc": smc,
            "sma_20": _safe_float(sma_20_val),
            "sma_50": _safe_float(sma_50_val),
            "sma_200": _safe_float(sma_200_val),
            "sma_50_slope": _safe_float(sma_50_slope),
            "atr_14": _safe_float(atr_14_val),
            "adx_14": adx_14,
            "plus_di_14": plus_di_14,
            "minus_di_14": minus_di_14,
            "trend_strength": trend_strength,
            "weekly_trend": weekly_trend,
            "weekly_ema_10": weekly_ema_10,
            "weekly_ema_30": weekly_ema_30,
            "mtf_aligned": mtf_aligned,
            "mansfield_rs": mansfield_rs,
            "rs_63d_alpha_pct": rs_63d_alpha_pct,
            "rs_rating": rs_rating,
            "delivery_pct": delivery_pct,
            "delivery_pct_20d_avg": delivery_pct_20d_avg,
            "delivery_ratio": delivery_ratio,
            "delivery_conviction": delivery_conviction,
            "rvol": _safe_float(rvol_val),
            "up_down_vol_ratio": _safe_float(ud_vol_ratio),
            "rsi_14": _safe_float(rsi_val),
            "macd": _safe_float(macd_val),
            "macd_signal": _safe_float(macd_sig),
            "bollinger_upper": _safe_float(bb_upper),
            "bollinger_middle": _safe_float(sma_20_val),
            "bollinger_lower": _safe_float(bb_lower),
            "bollinger_bandwidth": _safe_float(bb_width, 4),
            "bollinger_pct_b": _safe_float(bb_pct_b),
            "resistance_1": _safe_float(r1),
            "support_1": _safe_float(s1),
            "resistance_2": _safe_float(r2),
            "support_2": _safe_float(s2),
            "swing_high_20": _safe_float(swing_h20),
            "swing_low_20": _safe_float(swing_l20),
            "swing_high_60": _safe_float(swing_h60),
            "swing_low_60": _safe_float(swing_l60),
            "high_52w": _safe_float(h_52w),
            "low_52w": _safe_float(l_52w),
            "pct_from_52w_high": _safe_float(pct_52w),
            "technical_signals": signals,
            "detected_patterns": patterns
        }

    _CHART_INTERVAL_ALIASES = {
        "15m": "15m",
        "30m": "30m",
        "1h": "1h",
        "60m": "1h",
        "1d": "1d",
        "1wk": "1wk",
        "1w": "1wk",
        "1mo": "1mo",
        "1M": "1mo",
    }

    @classmethod
    def normalize_chart_interval(cls, interval: Optional[str]) -> str:
        raw = str(interval or "1d").strip()
        return cls._CHART_INTERVAL_ALIASES.get(raw, cls._CHART_INTERVAL_ALIASES.get(raw.lower(), "1d"))

    def get_chart_data(self, symbol: str, limit_days: int = 365, interval: str = "1d") -> Dict[str, Any]:
        """
        Extracts formatted historical candles, technical indicators, and patterns
        for interactive frontend charts (Canvas / SVG / Chart.js).
        Supports 1-year default lookback and customizable tick intervals from 15m to 1mo.
        """
        limit_days = max(1, min(int(limit_days or 365), 1825))
        norm_interval = self.normalize_chart_interval(interval)
        is_intraday = norm_interval in ("15m", "30m", "1h")
        note = None

        if is_intraday:
            df = self.rag_engine.fetch_intraday_history(symbol, interval=norm_interval, days=limit_days)
            if norm_interval in ("15m", "30m") and limit_days > 60:
                note = f"{norm_interval} tick data is capped at 60 days by market data provider"
        elif norm_interval in ("1wk", "1mo"):
            df_daily = self.rag_engine.load_symbol_history(symbol, limit_days=2000)
            if df_daily.empty:
                df = pd.DataFrame()
            else:
                df_idx = df_daily.copy()
                df_idx['DATE'] = pd.to_datetime(df_idx['DATE'])
                df_idx = df_idx.sort_values('DATE').set_index('DATE')
                rule = 'W-FRI' if norm_interval == '1wk' else 'ME'
                agg = {
                    'OPEN_PRICE': 'first',
                    'HIGH_PRICE': 'max',
                    'LOW_PRICE': 'min',
                    'CLOSE_PRICE': 'last',
                    'VOLUME': 'sum',
                }
                df = df_idx.resample(rule).agg(agg).dropna(subset=['CLOSE_PRICE']).reset_index()
        else:
            df = self.rag_engine.load_symbol_history(symbol, limit_days=limit_days + 250)

        if df.empty or len(df) < 2:
            return {
                "symbol": symbol,
                "interval": norm_interval,
                "days": limit_days,
                "candles": [],
                "patterns": [],
                **({"note": note} if note else {}),
            }

        df['DATE'] = pd.to_datetime(df['DATE'])
        df = self._compute_indicators(df)
        cutoff = df['DATE'].max() - pd.Timedelta(days=limit_days)
        df_chart = df[df['DATE'] >= cutoff].reset_index(drop=True)
        if df_chart.empty:
            df_chart = df.tail(1).reset_index(drop=True)

        date_fmt = '%Y-%m-%d %H:%M' if is_intraday else '%Y-%m-%d'
        candles = []
        for _, row in df_chart.iterrows():
            candles.append({
                "date": pd.Timestamp(row['DATE']).strftime(date_fmt),
                "open": round(float(row.get('OPEN_PRICE', row['CLOSE_PRICE'])), 2),
                "high": round(float(row.get('HIGH_PRICE', row['CLOSE_PRICE'])), 2),
                "low": round(float(row.get('LOW_PRICE', row['CLOSE_PRICE'])), 2),
                "close": round(float(row['CLOSE_PRICE']), 2),
                "volume": int(row.get('VOLUME', 0)),
                "ema_5": round(float(row['EMA_5']), 2) if pd.notna(row.get('EMA_5')) else None,
                "ema_13": round(float(row['EMA_13']), 2) if pd.notna(row.get('EMA_13')) else None,
                "ema_26": round(float(row['EMA_26']), 2) if pd.notna(row.get('EMA_26')) else None,
                "sma_20": round(float(row['SMA_20']), 2) if pd.notna(row.get('SMA_20')) else None,
                "sma_50": round(float(row['SMA_50']), 2) if pd.notna(row.get('SMA_50')) else None,
                "sma_200": round(float(row['SMA_200']), 2) if pd.notna(row.get('SMA_200')) else None,
                "bb_upper": round(float(row['BB_UPPER']), 2) if pd.notna(row.get('BB_UPPER')) else None,
                "bb_middle": round(float(row['SMA_20']), 2) if pd.notna(row.get('SMA_20')) else None,
                "bb_lower": round(float(row['BB_LOWER']), 2) if pd.notna(row.get('BB_LOWER')) else None,
                "rsi": round(float(row['RSI_14']), 1) if pd.notna(row.get('RSI_14')) else None
            })

        patterns = self.detect_chart_patterns(df) if norm_interval == "1d" and len(df) >= 20 else []

        res = {
            "symbol": symbol,
            "interval": norm_interval,
            "days": limit_days,
            "candles": candles,
            "patterns": patterns,
            "last_price": round(float(df_chart['CLOSE_PRICE'].iloc[-1]), 2),
            "bb_upper": round(float(df_chart['BB_UPPER'].iloc[-1]), 2) if pd.notna(df_chart['BB_UPPER'].iloc[-1]) else None,
            "bb_lower": round(float(df_chart['BB_LOWER'].iloc[-1]), 2) if pd.notna(df_chart['BB_LOWER'].iloc[-1]) else None,
            "sma_20": round(float(df_chart['SMA_20'].iloc[-1]), 2) if pd.notna(df_chart['SMA_20'].iloc[-1]) else None
        }
        if note:
            res["note"] = note
        return res
