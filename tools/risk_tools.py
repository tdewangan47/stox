"""
Risk & Volatility Management Engine.
Calculates Beta, Maximum Drawdown, Value at Risk (VaR 95%),
optimal stop-loss placement, and target risk-reward ratios for stock symbols.
"""

import os
import json
import numpy as np
import pandas as pd
from typing import Dict, Any, Optional

from tools.historical_data_tools import HistoricalDataEngine
from tools.indicators import wilder_atr, snap_nse_tick
from storage.cache_manager import CacheManager

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check_circuit_and_surveillance(
    df: pd.DataFrame,
    symbol: str = "",
    surveillance_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Detects recent 20-bar NSE circuit freezes, optional ASM/GSM surveillance status
    from `data/nse_surveillance.json`, and 20-day average daily turnover (Rs Cr).
    """
    sym_u = str(symbol or "").upper().strip()
    surv_list_status: Optional[str] = None
    s_path = surveillance_path or os.path.join(PROJECT_ROOT, "data", "nse_surveillance.json")
    if sym_u and s_path and os.path.exists(s_path):
        try:
            with open(s_path, "r", encoding="utf-8") as f:
                sdata = json.load(f) or {}
            asm_set = {str(x).upper().strip() for x in (sdata.get("asm") or [])}
            gsm_set = {str(x).upper().strip() for x in (sdata.get("gsm") or [])}
            if sym_u in gsm_set:
                surv_list_status = "GSM"
            elif sym_u in asm_set:
                surv_list_status = "ASM"
        except Exception:
            pass

    circuit_lock_days_20d = 0
    avg_daily_turnover_cr: Optional[float] = None
    if df is not None and not df.empty and "CLOSE_PRICE" in df.columns:
        tail_df = df.tail(20).copy()
        c = pd.to_numeric(tail_df["CLOSE_PRICE"], errors="coerce")
        h = pd.to_numeric(tail_df["HIGH_PRICE"], errors="coerce") if "HIGH_PRICE" in tail_df.columns else c
        l = pd.to_numeric(tail_df["LOW_PRICE"], errors="coerce") if "LOW_PRICE" in tail_df.columns else c
        prev_c = c.shift(1)
        ret = (c - prev_c).abs() / prev_c.replace(0, np.nan)
        hl_spread = (h - l).abs() / c.clip(lower=1e-6)

        freeze_mask = (((h - l).abs() <= 1e-6) & (ret.fillna(0.0) >= 0.018)) | (
            (ret.fillna(0.0) >= 0.048) & (hl_spread < 0.005)
        )
        circuit_lock_days_20d = int(freeze_mask.sum())

        if "VOLUME" in tail_df.columns:
            vol = pd.to_numeric(tail_df["VOLUME"], errors="coerce").fillna(0.0)
            turnover = (c.fillna(0.0) * vol)
            if (turnover > 0).any():
                avg_daily_turnover_cr = round(float(turnover.mean()) / 1e7, 2)

    surveillance_flag = bool(surv_list_status) or (circuit_lock_days_20d >= 2)
    if surv_list_status == "GSM" or circuit_lock_days_20d >= 3:
        circuit_risk = "HIGH"
    elif surveillance_flag:
        circuit_risk = "ELEVATED"
    else:
        circuit_risk = "LOW"

    warning_parts = []
    if surv_list_status:
        warning_parts.append(f"NSE {surv_list_status} surveillance list")
    if circuit_lock_days_20d >= 2:
        warning_parts.append(f"{circuit_lock_days_20d} recent circuit-locked sessions")
    surveillance_warning = (
        f"Circuit/Surveillance caution ({', '.join(warning_parts)})"
        if warning_parts
        else None
    )

    return {
        "circuit_lock_days_20d": circuit_lock_days_20d,
        "surveillance_status": surv_list_status,
        "surveillance_flag": surveillance_flag,
        "circuit_risk": circuit_risk,
        "avg_daily_turnover_cr": avg_daily_turnover_cr,
        "surveillance_warning": surveillance_warning,
    }


class RiskManagementEngine:
    def __init__(self, rag_engine: Optional[HistoricalDataEngine] = None, cache_manager: Optional[CacheManager] = None):
        self.rag_engine = rag_engine or HistoricalDataEngine(cache_manager=cache_manager)

    def evaluate_risk(self, symbol: str) -> Dict[str, Any]:
        """Calculates quantitative risk parameters for a target symbol."""
        df = self.rag_engine.load_symbol_history(symbol)
        if df.empty or len(df) < 30:
            return {"symbol": symbol, "status": "Insufficient data for risk calculations."}

        close = df['CLOSE_PRICE']
        daily_returns = close.pct_change().dropna()

        # Volatility (Annualized Standard Deviation)
        daily_vol = daily_returns.std()
        annualized_vol = round(daily_vol * np.sqrt(252) * 100, 2)

        # Value at Risk (VaR 95% 1-day)
        var_95 = round(np.percentile(daily_returns, 5) * 100, 2)

        # Maximum Drawdown (1-year Peak to Trough — strictly last 252 sessions)
        close_1y = close.tail(252)
        rolling_max = close_1y.cummax()
        drawdown = (close_1y - rolling_max) / rolling_max
        max_drawdown = round(float(drawdown.min()) * 100, 2)

        # Risk-adjusted return ratios (1Y annualized, 6.5% India 10Y G-Sec risk-free rate)
        returns_1y = close_1y.pct_change().dropna()
        sharpe_ratio: Optional[float] = None
        sortino_ratio: Optional[float] = None
        if len(returns_1y) >= 30:
            ann_ret = float(returns_1y.mean()) * 252.0
            ann_std = float(returns_1y.std()) * np.sqrt(252.0)
            rf = 0.065
            if ann_std > 1e-6:
                sharpe_ratio = round((ann_ret - rf) / ann_std, 2)
            downside = returns_1y[returns_1y < 0]
            if len(downside) >= 5:
                down_std = float(downside.std()) * np.sqrt(252.0)
                if down_std > 1e-6:
                    sortino_ratio = round((ann_ret - rf) / down_std, 2)

        # Beta vs Nifty 50 (^NSEI) from cached benchmark history (non-blocking)
        beta_vs_nifty: Optional[float] = None
        try:
            if hasattr(self.rag_engine, "load_benchmark_history") and "DATE" in df.columns:
                bench_df = self.rag_engine.load_benchmark_history("^NSEI", limit_days=300, allow_fetch=False)
                if bench_df is not None and not bench_df.empty and "DATE" in bench_df.columns and "CLOSE_PRICE" in bench_df.columns:
                    s_df = df[["DATE", "CLOSE_PRICE"]].tail(252).copy()
                    b_df = bench_df[["DATE", "CLOSE_PRICE"]].tail(252).copy()
                    s_df["DATE"] = pd.to_datetime(s_df["DATE"]).dt.normalize()
                    b_df["DATE"] = pd.to_datetime(b_df["DATE"]).dt.normalize()
                    merged = pd.merge(s_df, b_df, on="DATE", suffixes=("_s", "_b")).sort_values("DATE")
                    if len(merged) >= 30:
                        rs = merged["CLOSE_PRICE_s"].pct_change().dropna()
                        rb = merged["CLOSE_PRICE_b"].pct_change().dropna()
                        var_b = float(rb.var())
                        if var_b > 1e-9:
                            beta_vs_nifty = round(float(rs.cov(rb)) / var_b, 2)
        except Exception:
            beta_vs_nifty = None

        # True Structural Risk Management (Wilder ATR-14 & Swing Pivots)
        last_price = float(close.iloc[-1])
        high = df['HIGH_PRICE']
        low = df['LOW_PRICE']
        atr_series = wilder_atr(high, low, close, 14).dropna()
        atr_14 = float(atr_series.iloc[-1]) if not atr_series.empty else float(last_price * 0.025)
        atr_pct = (atr_14 / last_price) if last_price > 0 else 0.025

        # 15-day Structural Swing Support (Low)
        recent_lows = low.tail(15)
        swing_low = float(recent_lows.min()) if not recent_lows.empty else last_price * 0.95

        # ATR-Adaptive Stop Loss: bounds scale naturally between calm blue-chips & high-beta midcaps
        min_risk_pct = max(0.015, min(0.06, 1.5 * atr_pct))
        max_risk_pct = max(min_risk_pct + 0.015, min(0.12, 3.0 * atr_pct))
        raw_sl = min(swing_low * 0.995, last_price - (1.8 * atr_14))
        risk_dist = last_price - raw_sl
        risk_pct = (risk_dist / last_price) if last_price > 0 else min_risk_pct

        if risk_pct < min_risk_pct:
            raw_sl = last_price * (1.0 - min_risk_pct)
        elif risk_pct > max_risk_pct:
            raw_sl = last_price * (1.0 - max_risk_pct)

        tick_size = 0.01 if last_price < 250.0 else 0.05
        suggested_stop_loss = snap_nse_tick(raw_sl, direction="down")
        if suggested_stop_loss >= last_price:
            suggested_stop_loss = round(max(0.05, last_price - tick_size), 2)

        risk_amount = max(0.01, last_price - suggested_stop_loss)

        # Structural Resistance-Aware Target: anchor to nearest overhead swing/52W resistance when
        # meaningfully above current price, otherwise project 2.5x ATR (never mechanically force 1:2.0 R:R).
        swing_high_60 = float(high.tail(60).max()) if not high.empty else last_price + 2.5 * atr_14
        high_52w = float(high.tail(min(252, len(high))).max()) if not high.empty else swing_high_60
        overhead_candidates = [
            lvl for lvl in (swing_high_60, high_52w)
            if lvl > last_price + (0.5 * atr_14)
        ]
        if overhead_candidates:
            raw_target = min(overhead_candidates)
        else:
            # In blue-sky / 52W breakout territory, use measured ATR expansion
            raw_target = last_price + (2.5 * atr_14)

        suggested_target_1 = snap_nse_tick(raw_target, direction="nearest")
        if suggested_target_1 <= last_price:
            suggested_target_1 = snap_nse_tick(last_price + tick_size, direction="up")
        risk_reward_ratio = round((suggested_target_1 - last_price) / risk_amount, 2)

        # Risk Classification
        risk_level = "Moderate Risk"
        if annualized_vol > 35:
            risk_level = "High Risk / High Volatility"
        elif annualized_vol < 18:
            risk_level = "Low Volatility / Stable"

        circ = check_circuit_and_surveillance(df, symbol=symbol)
        rt_cost_pct = estimate_round_trip_cost_pct(circ.get("avg_daily_turnover_cr"))
        cost_rs = last_price * (rt_cost_pct / 100.0)
        net_reward = max(0.0, (suggested_target_1 - last_price) - cost_rs)
        net_risk = max(0.01, risk_amount + cost_rs)
        net_rr = round(net_reward / net_risk, 2)

        pos_1l = compute_position_sizing(
            entry_price=last_price,
            stop_loss=suggested_stop_loss,
            portfolio_capital=100_000.0,
            risk_per_trade_pct=1.0,
        )

        return {
            "symbol": symbol,
            "last_price": last_price,
            "atr_14": round(atr_14, 2),
            "atr_pct": round(atr_pct * 100.0, 2),
            "tick_size": tick_size,
            "stop_method": "ATR-Adaptive",
            "annualized_volatility_pct": annualized_vol,
            "beta_vs_nifty": beta_vs_nifty,
            "sharpe_ratio": sharpe_ratio,
            "sortino_ratio": sortino_ratio,
            "value_at_risk_95_pct": abs(var_95),
            "max_drawdown_pct": abs(max_drawdown),
            "suggested_stop_loss": suggested_stop_loss,
            "suggested_target_price": suggested_target_1,
            "risk_reward_ratio": f"1:{risk_reward_ratio}",
            "net_risk_reward_ratio": f"1:{net_rr}",
            "est_round_trip_cost_pct": rt_cost_pct,
            "position_sizing_per_1l": pos_1l,
            "risk_classification": risk_level,
            "circuit_lock_days_20d": circ["circuit_lock_days_20d"],
            "surveillance_flag": circ["surveillance_flag"],
            "circuit_risk": circ["circuit_risk"],
            "avg_daily_turnover_cr": circ["avg_daily_turnover_cr"],
            "surveillance_warning": circ["surveillance_warning"],
        }


def compute_position_sizing(
    entry_price: float,
    stop_loss: float,
    portfolio_capital: float = 100_000.0,
    risk_per_trade_pct: float = 1.0,
    max_position_pct: float = 20.0,
) -> Dict[str, Any]:
    """
    Strictly advisory ATR/stop-loss position sizing calculator (read-only math).
    Computes exact share quantity and capital allocation for a given % portfolio risk.
    """
    if entry_price <= 0 or stop_loss <= 0 or entry_price <= stop_loss or portfolio_capital <= 0:
        return {
            "portfolio_capital": round(float(portfolio_capital), 2),
            "risk_per_trade_pct": round(float(risk_per_trade_pct), 2),
            "max_risk_amount": 0.0,
            "risk_per_share": 0.0,
            "suggested_qty": 0,
            "position_value": 0.0,
            "capital_allocation_pct": 0.0,
        }
    max_risk_amt = portfolio_capital * (risk_per_trade_pct / 100.0)
    risk_per_share = entry_price - stop_loss
    raw_qty = int(max_risk_amt // risk_per_share)
    max_cap_amt = portfolio_capital * (max_position_pct / 100.0)
    cap_qty = int(max_cap_amt // entry_price)
    qty = max(0, min(raw_qty, cap_qty))
    pos_val = round(qty * entry_price, 2)
    alloc_pct = round((pos_val / portfolio_capital) * 100.0, 2) if portfolio_capital > 0 else 0.0
    return {
        "portfolio_capital": round(float(portfolio_capital), 2),
        "risk_per_trade_pct": round(float(risk_per_trade_pct), 2),
        "max_risk_amount": round(max_risk_amt, 2),
        "risk_per_share": round(risk_per_share, 2),
        "suggested_qty": qty,
        "position_value": pos_val,
        "capital_allocation_pct": alloc_pct,
    }


def estimate_round_trip_cost_pct(avg_turnover_cr: Optional[float] = None) -> float:
    """
    Deterministic Indian NSE CNC round-trip transaction cost + liquidity-scaled slippage (%).
    Includes STT (0.20% RT), NSE/SEBI/Stamp/GST (~0.06% RT), and bid-ask slippage.
    """
    statutory_rt_pct = 0.26
    if avg_turnover_cr is None or avg_turnover_cr <= 0:
        slippage_pct = 0.15
    elif avg_turnover_cr >= 50.0:
        slippage_pct = 0.05
    elif avg_turnover_cr >= 10.0:
        slippage_pct = 0.12
    else:
        slippage_pct = 0.25
    return round(statutory_rt_pct + slippage_pct, 2)
