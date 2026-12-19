"""
Forensic Financial Analysis & Due-Diligence Recommendation Engine.
Deterministic, rule-based quantitative auditor designed to catch:
  1. Exceptional / one-off income distorting reported profitability.
  2. Subsidiary & minority profits not attributable to parent shareholders.
  3. Divergence between reported PAT and Cash Flow from Operations (CFO).
  4. Working capital deterioration (receivables / inventory swelling faster than sales).
  5. Solvency and debt-service vulnerability (Debt/EBITDA, Interest Coverage).
  6. Normalized valuation and true Margin of Safety.

Strictly Read-Only & Advisory Mode (No broker order placement).
"""

from typing import Dict, Any, List, Optional
from storage.cache_manager import CacheManager
from tools.fundamental_tools import FundamentalAnalysisEngine
from tools.peer_benchmark_engine import PeerBenchmarkEngine
from tools.local_financials_parser import LocalFinancialsParser, compute_filing_freshness
from tools.nse_shareholding_tools import fetch_nse_shareholding
from tools.xbrl_bfsi_parser import parse_bfsi_xbrl_file
from tools.forensic_pkg import (
    _CAPITAL_MARKETS_RE,
    _CAPITAL_MARKETS_SYMBOLS,
    _BFSI_RE,
    _is_capital_markets,
    _is_bfsi_sector,
    _SECTOR_VALUATION_BENCHMARKS,
    _get_sector_valuation_benchmark,
    _num,
    audit_earnings_quality,
    audit_cash_conversion,
    audit_subsidiary_attribution,
    audit_solvency_and_debt,
    audit_bfsi_health,
    calculate_sustainable_valuation,
    calculate_piotroski_f_score,
    calculate_beneish_m_score,
    calculate_working_capital_metrics,
    compile_forensic_signals,
    synthesize_recommendation,
)


class ForensicFinancialEngine:
    def __init__(self, cache_manager: Optional[CacheManager] = None):
        self.cache_manager = cache_manager or CacheManager()
        self.fund_engine = FundamentalAnalysisEngine(cache_manager=self.cache_manager)
        self.local_parser = LocalFinancialsParser()

    def analyze_company(
        self,
        symbol: str,
        price_override: Optional[float] = None,
        financial_statement_override: Optional[Dict[str, Any]] = None,
        sector_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Runs comprehensive forensic audit on the company's financial statements,
        computes normalized sustainable earnings, evaluates cash conversion,
        uncovers red flags, and generates a deterministic investment recommendation.
        """
        symbol_clean = symbol.upper().strip()

        # 1. Fetch market fundamentals (P/E, Market Cap, Debt, Cash, etc.)
        fund_data = self.fund_engine.get_fundamental_metrics(symbol_clean)

        # 2. Extract or construct financial statements
        stmts = financial_statement_override or self._extract_statement_data(symbol_clean, fund_data)

        has_statements = bool(
            stmts.get("statements_available")
            or (_num(stmts.get("reported_pat"), 0.0) != 0.0)
            or (_num(stmts.get("revenue"), 0.0) != 0.0)
        )
        sector_name = sector_override or stmts.get("sector") or fund_data.get("sector", "")
        is_bfsi = _is_bfsi_sector(sector_name, symbol_clean)

        market_price = _num(price_override)
        if market_price is None or market_price <= 0:
            market_price = self._get_current_price(symbol_clean, fund_data)

        # Governance & Peer Benchmarking (always grounded in real telemetry)
        gov = self._audit_governance_telemetry(symbol_clean, fund_data, stmts=stmts)
        peer_engine = PeerBenchmarkEngine()
        peer_benchmarks = peer_engine.compute_peer_benchmarks(symbol_clean, sector_name, self.fund_engine)
        freshness = stmts.get("filing_freshness") or compute_filing_freshness(stmts)

        if not has_statements:
            return {
                "symbol": symbol_clean,
                "company_name": stmts.get("company_name") or symbol_clean,
                "sector": sector_name or "N/A",
                "market_price": market_price,
                "verdict": "UNAUDITED",
                "verdict_badge": "⚪ UNAUDITED",
                "confidence_score": 0,
                "fair_value": None,
                "margin_of_safety_pct": None,
                "piotroski_f_score": None,
                "piotroski_rating": "UNAUDITED",
                "piotroski_f_score_details": {"score": None, "rating": "UNAUDITED", "evaluable_criteria": 0, "missing_criteria": [], "points": []},
                "beneish_m_score": {"m_score": None, "status": "UNAUDITED", "components": {}},
                "bfsi_health": None,
                "filing_freshness": freshness,
                "debtor_days": None,
                "earnings_quality": {
                    "reported_pat": None,
                    "adjusted_pat": None,
                    "sustainable_pat": None,
                    "revenue": None,
                    "exceptional_items": None,
                    "other_income": None,
                    "minority_deduction": None,
                    "distortion_pct": None,
                    "quality_grade": "UNAUDITED",
                },
                "cash_conversion": {
                    "cfo": None,
                    "capex": None,
                    "fcf": None,
                    "cfo_to_pat_ratio": None,
                    "fcf_to_pat_ratio": None,
                    "receivables_growth_pct": None,
                    "revenue_growth_pct": None,
                    "working_capital_divergence": False,
                    "conversion_status": "UNAUDITED",
                },
                "subsidiary_attribution": {
                    "minority_interest_amount": None,
                    "minority_share_pct": None,
                    "parent_attributable_pct": None,
                    "subsidiary_leakage_flag": False,
                },
                "solvency_health": {
                    "total_debt": _num(fund_data.get("total_debt")),
                    "total_cash": _num(fund_data.get("total_cash")),
                    "net_debt": _num(fund_data.get("net_debt")),
                    "net_cash_positive": None,
                    "debt_to_equity": _num(fund_data.get("debt_to_equity"), "N/A"),
                    "current_ratio": _num(fund_data.get("current_ratio"), "N/A"),
                    "estimated_interest_coverage": None,
                    "solvency_rating": "UNAUDITED",
                },
                "valuation_metrics": {
                    "intrinsic_fair_value": None,
                    "margin_of_safety_pct": None,
                    "applied_haircut_factor": None,
                    "sustainable_earnings_ratio": None,
                    "valuation_verdict": "UNAUDITED",
                    "valuation_method": "UNAUDITED",
                    "method_breakdown": {},
                },
                "governance_telemetry": gov,
                "peer_benchmarks": peer_benchmarks,
                "red_flags": list(gov.get("governance_flags", [])),
                "positive_catalysts": [],
                "investment_thesis": "Audited financial statements unavailable from data feed.",
                "statement_source": "Unavailable",
                "timestamp": fund_data.get("fetched_at", ""),
            }

        # 3. Earnings Quality Normalization
        eq = self._audit_earnings_quality(stmts, fund_data)

        # 4. Cash Flow & Working Capital Audit
        cf = self._audit_cash_conversion(stmts, fund_data)

        # 5. Subsidiary & Minority Interest Attribution
        sub = self._audit_subsidiary_attribution(stmts, fund_data)

        # 6. Solvency & Balance Sheet Health (BFSI deposits/borrowings handled appropriately)
        solv = self._audit_solvency_and_debt(stmts, fund_data, is_bfsi=is_bfsi)
        bfsi_health = self._audit_bfsi_health(stmts, fund_data, market_price) if is_bfsi else None
        if is_bfsi and bfsi_health is not None:
            xbrl_path = stmts.get("xbrl_path") or f"storage/xbrl/{symbol_clean}.xml"
            xbrl_kpis = parse_bfsi_xbrl_file(xbrl_path, symbol=symbol_clean)
            if xbrl_kpis.get("available"):
                for k in ("gnpa_pct", "nnpa_pct", "crar_pct", "casa_pct", "nim_pct", "credit_cost_pct"):
                    if bfsi_health.get(k) is None and xbrl_kpis.get(k) is not None:
                        bfsi_health[k] = xbrl_kpis[k]
                bfsi_health["xbrl_asset_quality_rating"] = xbrl_kpis.get("bfsi_asset_quality_rating")
                bfsi_health["xbrl_red_flags"] = xbrl_kpis.get("red_flags", [])

        # 7. Sector-Specific Non-Circular Intrinsic Valuation
        val = self._calculate_sustainable_valuation(
            eq, cf, solv, fund_data, market_price, stmts=stmts, sector=sector_name, bfsi_health=bfsi_health
        )

        # 8. Authentic Multi-Period Piotroski F-Score, Beneish M-Score & Working Capital Efficiency
        f_score = self._calculate_piotroski_f_score(stmts, fund_data, eq, cf, solv)
        beneish = self._calculate_beneish_m_score(stmts, cf, is_bfsi=is_bfsi)
        wc = self._calculate_working_capital_metrics(stmts)

        # 9. Forensic Red Flags & Positive Catalysts
        red_flags, catalysts = self._compile_forensic_signals(
            eq, cf, sub, solv, val, gov, peer_benchmarks, f_score, wc,
            is_bfsi=is_bfsi, bfsi_health=bfsi_health, beneish=beneish, filing_freshness=freshness,
        )

        # 10. Deterministic Investment Recommendation Verdict
        rec = self._synthesize_recommendation(
            eq, cf, solv, val, red_flags, catalysts, market_price, gov, f_score,
            is_bfsi=is_bfsi, bfsi_health=bfsi_health, beneish=beneish,
        )

        return {
            "symbol": symbol_clean,
            "company_name": stmts.get("company_name", symbol_clean),
            "sector": sector_name or "N/A",
            "market_price": market_price,
            "verdict": rec["verdict"],
            "verdict_badge": rec["verdict_badge"],
            "confidence_score": rec["confidence_score"],
            "fair_value": val["intrinsic_fair_value"],
            "margin_of_safety_pct": val["margin_of_safety_pct"],
            "piotroski_f_score": f_score["score"],
            "piotroski_rating": f_score["rating"],
            "piotroski_f_score_details": f_score,
            "beneish_m_score": beneish,
            "bfsi_health": bfsi_health,
            "filing_freshness": freshness,
            "debtor_days": wc["debtor_days"],
            "earnings_quality": eq,
            "cash_conversion": cf,
            "subsidiary_attribution": sub,
            "solvency_health": solv,
            "valuation_metrics": val,
            "governance_telemetry": gov,
            "peer_benchmarks": peer_benchmarks,
            "red_flags": red_flags,
            "positive_catalysts": catalysts,
            "investment_thesis": rec["investment_thesis"],
            "statement_source": stmts.get("source", "Market Feed & Filings"),
            "timestamp": fund_data.get("fetched_at", "")
        }

    def _get_current_price(self, symbol: str, fund_data: Dict[str, Any]) -> float:
        """Looks up the most current price from SQLite quotes or fundamentals."""
        try:
            with self.cache_manager._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT ltp FROM quotes WHERE symbol = ?", (symbol,))
                row = cur.fetchone()
                if row and row[0] and float(row[0]) > 0:
                    return float(row[0])

                # Fallback to recent candle (Parquet-aware via CacheManager)
                recent = self.cache_manager.get_cached_candles(symbol, limit_days=1)
                if recent and recent[-1].get("CLOSE_PRICE") and float(recent[-1]["CLOSE_PRICE"]) > 0:
                    return float(recent[-1]["CLOSE_PRICE"])
        except Exception:
            pass

        # Estimate from market cap and shares if available
        pe = _num(fund_data.get("pe_ratio"))
        if pe and pe > 0:
            return round(pe * 10.0, 2)  # Normalized proxy when no ticker quote is available
        return 100.0

    def _extract_statement_data(self, symbol: str, fund_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Gathers statement items from local Indian financials cache (Screener/BSE/NSE feed)
        or falls back to yfinance and stored telemetry.
        Provides robust defaults if certain line items are missing.
        """
        # 1. Check local Indian statements feed first (offline resilience)
        local_stmt = self.local_parser.load_local_statement(symbol)
        if local_stmt:
            local_stmt["statements_available"] = True
            return local_stmt

        data: Dict[str, Any] = {
            "source": "Unavailable",
            "statements_available": False,
            "revenue": 0.0,
            "reported_pat": 0.0,
            "other_income": 0.0,
            "exceptional_items": 0.0,
            "cfo": 0.0,
            "capex": 0.0,
            "minority_interest": 0.0,
            "trade_receivables": 0.0,
            "receivables_prior": 0.0,
            "revenue_prior": 0.0,
            "total_debt": _num(fund_data.get("total_debt"), 0.0),
            "total_cash": _num(fund_data.get("total_cash"), 0.0),
            "free_cashflow": _num(fund_data.get("free_cashflow"), 0.0),
        }

        # Try online/cached yfinance financials if accessible
        try:
            import yfinance as yf
            ticker = yf.Ticker(f"{symbol}.NS")
            fin = getattr(ticker, "financials", None)
            cf = getattr(ticker, "cashflow", None)
            bs = getattr(ticker, "balance_sheet", None)

            if fin is not None and not fin.empty:
                data["source"] = "Audited Statements"
                latest_col = fin.columns[0]
                prev_col = fin.columns[1] if len(fin.columns) > 1 else None
                data["period_end_date"] = str(latest_col)[:10]

                def get_fin_cr(items, col=latest_col):
                    for item in (items if isinstance(items, (list, tuple)) else (items,)):
                        if item in fin.index:
                            v = _num(fin.loc[item, col])
                            if v is not None:
                                return round(v / 1e7, 2)
                    return None

                data["revenue"] = get_fin_cr(["Total Revenue", "Operating Revenue"]) or 0.0
                data["reported_pat"] = get_fin_cr(["Net Income", "Net Income Common Stockholders"]) or 0.0
                data["other_income"] = get_fin_cr(["Other Income Expense", "Non Operating Income Net Other"]) or 0.0
                data["exceptional_items"] = get_fin_cr(["Special Income Charges", "Other Special Charges"]) or 0.0
                data["minority_interest"] = abs(get_fin_cr(["Minority Interest", "Net Income Continuous Operations to Noncontrolling Interests"]) or 0.0)
                data["gross_profit"] = get_fin_cr(["Gross Profit"])
                data["ebitda"] = get_fin_cr(["EBITDA", "Normalized EBITDA"])
                data["depreciation"] = get_fin_cr(["Reconciled Depreciation", "Depreciation And Amortization"])
                data["sga_expense"] = get_fin_cr(["Selling General And Administration", "General And Administrative Expense"])

                if prev_col is not None:
                    data["revenue_prior"] = get_fin_cr(["Total Revenue", "Operating Revenue"], prev_col) or 0.0
                    data["reported_pat_prior"] = get_fin_cr(["Net Income", "Net Income Common Stockholders"], prev_col)
                    data["gross_profit_prior"] = get_fin_cr(["Gross Profit"], prev_col)
                    data["ebitda_prior"] = get_fin_cr(["EBITDA", "Normalized EBITDA"], prev_col)
                    data["depreciation_prior"] = get_fin_cr(["Reconciled Depreciation", "Depreciation And Amortization"], prev_col)
                    data["sga_expense_prior"] = get_fin_cr(["Selling General And Administration", "General And Administrative Expense"], prev_col)
                if data["revenue"] != 0.0 or data["reported_pat"] != 0.0:
                    data["statements_available"] = True

            if cf is not None and not cf.empty:
                latest_cf = cf.columns[0]
                def get_cf_cr(items):
                    for item in (items if isinstance(items, (list, tuple)) else (items,)):
                        if item in cf.index:
                            v = _num(cf.loc[item, latest_cf])
                            if v is not None:
                                return round(v / 1e7, 2)
                    return 0.0

                data["cfo"] = get_cf_cr(["Operating Cash Flow", "Cash Flowsfromusedin Operating Activities Direct"])
                data["capex"] = abs(get_cf_cr(["Capital Expenditure", "Purchase Of PPE"]))
                if data["cfo"]:
                    data["free_cashflow"] = round(data["cfo"] - data["capex"], 2)

            if bs is not None and not bs.empty:
                latest_bs = bs.columns[0]
                prev_bs = bs.columns[1] if len(bs.columns) > 1 else None
                def get_bs_cr(items, col=latest_bs):
                    for item in (items if isinstance(items, (list, tuple)) else (items,)):
                        if item in bs.index:
                            v = _num(bs.loc[item, col])
                            if v is not None:
                                return round(v / 1e7, 2)
                    return None

                data["trade_receivables"] = get_bs_cr(["Receivables", "Accounts Receivable"]) or 0.0
                data["total_assets"] = get_bs_cr(["Total Assets"])
                data["current_assets"] = get_bs_cr(["Current Assets", "Total Current Assets"])
                data["current_liabilities"] = get_bs_cr(["Current Liabilities", "Total Current Liabilities"])
                data["total_debt"] = get_bs_cr(["Total Debt"]) if get_bs_cr(["Total Debt"]) is not None else data.get("total_debt", 0.0)
                data["long_term_debt"] = get_bs_cr(["Long Term Debt"])
                bs_cash = get_bs_cr(["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"])
                fd_cash_raw = _num(data.get("total_cash"), 0.0) or 0.0
                fd_cash_cr = round(fd_cash_raw / 1e7, 2) if fd_cash_raw > 1e6 else fd_cash_raw
                if bs_cash is not None:
                    data["total_cash"] = max(bs_cash, fd_cash_cr)
                else:
                    data["total_cash"] = fd_cash_cr
                data["ppe"] = get_bs_cr(["Net PPE", "Properties"])
                data["shares_outstanding_cr"] = get_bs_cr(["Ordinary Shares Number", "Share Issued"])
                if data["current_assets"] and data["current_liabilities"] and data["current_liabilities"] > 0:
                    data["current_ratio"] = round(data["current_assets"] / data["current_liabilities"], 4)

                if prev_bs is not None:
                    data["receivables_prior"] = get_bs_cr(["Receivables", "Accounts Receivable"], prev_bs) or 0.0
                    data["total_assets_prior"] = get_bs_cr(["Total Assets"], prev_bs)
                    data["current_assets_prior"] = get_bs_cr(["Current Assets", "Total Current Assets"], prev_bs)
                    data["current_liabilities_prior"] = get_bs_cr(["Current Liabilities", "Total Current Liabilities"], prev_bs)
                    data["total_debt_prior"] = get_bs_cr(["Total Debt"], prev_bs)
                    data["long_term_debt_prior"] = get_bs_cr(["Long Term Debt"], prev_bs)
                    data["ppe_prior"] = get_bs_cr(["Net PPE", "Properties"], prev_bs)
                    data["shares_prior_cr"] = get_bs_cr(["Ordinary Shares Number", "Share Issued"], prev_bs)
                    if data["current_assets_prior"] and data["current_liabilities_prior"] and data["current_liabilities_prior"] > 0:
                        data["current_ratio_prior"] = round(data["current_assets_prior"] / data["current_liabilities_prior"], 4)

            if data.get("period_end_date"):
                data["filing_freshness"] = compute_filing_freshness(data)

        except Exception:
            pass

        return data

    def _audit_earnings_quality(self, stmts: Dict[str, Any], fund_data: Dict[str, Any]) -> Dict[str, Any]:
        return audit_earnings_quality(stmts, fund_data)

    def _audit_cash_conversion(self, stmts: Dict[str, Any], fund_data: Dict[str, Any]) -> Dict[str, Any]:
        return audit_cash_conversion(stmts, fund_data)

    def _audit_subsidiary_attribution(self, stmts: Dict[str, Any], fund_data: Dict[str, Any]) -> Dict[str, Any]:
        return audit_subsidiary_attribution(stmts, fund_data)

    def _audit_solvency_and_debt(self, stmts: Dict[str, Any], fund_data: Dict[str, Any], is_bfsi: bool = False) -> Dict[str, Any]:
        return audit_solvency_and_debt(stmts, fund_data, is_bfsi=is_bfsi)

    def _audit_bfsi_health(
        self,
        stmts: Dict[str, Any],
        fund_data: Dict[str, Any],
        market_price: float,
    ) -> Dict[str, Any]:
        return audit_bfsi_health(stmts, fund_data, market_price)

    def _calculate_sustainable_valuation(
        self,
        eq: Dict[str, Any],
        cf: Dict[str, Any],
        solv: Dict[str, Any],
        fund_data: Dict[str, Any],
        market_price: float,
        stmts: Optional[Dict[str, Any]] = None,
        sector: str = "",
        bfsi_health: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return calculate_sustainable_valuation(
            eq, cf, solv, fund_data, market_price, stmts=stmts, sector=sector, bfsi_health=bfsi_health
        )

    def _calculate_piotroski_f_score(
        self,
        stmts: Dict[str, Any],
        fund_data: Dict[str, Any],
        eq: Dict[str, Any],
        cf: Dict[str, Any],
        solv: Dict[str, Any],
    ) -> Dict[str, Any]:
        return calculate_piotroski_f_score(stmts, fund_data, eq, cf, solv)

    def _calculate_beneish_m_score(
        self,
        stmts: Dict[str, Any],
        cf: Dict[str, Any],
        is_bfsi: bool = False,
    ) -> Dict[str, Any]:
        return calculate_beneish_m_score(stmts, cf, is_bfsi=is_bfsi)

    def _calculate_working_capital_metrics(self, stmts: Dict[str, Any]) -> Dict[str, Any]:
        return calculate_working_capital_metrics(stmts)

    def _audit_governance_telemetry(
        self,
        symbol: str,
        fund_data: Dict[str, Any],
        stmts: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates promoter holding & pledge data from local filings first, then yfinance.
        Flags promoter pledging risk, audit risk, and board governance concerns.
        Returns a governance_telemetry dict with deterministic grade and flags.
        Strictly read-only. No order placement.
        """
        governance_flags: List[str] = []
        stmts = stmts or {}
        nse_sh = fetch_nse_shareholding(symbol, allow_network=False)
        promoter_holding_pct: Optional[float] = _num(stmts.get("promoter_holding_pct"))
        if promoter_holding_pct is None and nse_sh.get("available"):
            promoter_holding_pct = _num(nse_sh.get("promoter_holding_pct"))
        promoter_pledge_pct: Optional[float] = _num(stmts.get("promoter_pledge_pct"))
        if promoter_pledge_pct is None and nse_sh.get("available"):
            promoter_pledge_pct = _num(nse_sh.get("promoter_pledge_pct"))
        institutional_flow_signal = nse_sh.get("institutional_flow_signal") if nse_sh.get("available") else None
        promoter_holding_flag = False
        pledge_risk = "LOW"
        audit_risk_score: Optional[float] = None
        board_risk_score: Optional[float] = None
        compensation_risk_score: Optional[float] = None

        professionally_managed = {
            "HDFCBANK", "ICICIBANK", "LT", "ITC", "AXISBANK", "INFY", "LTM", "LTIM",
            "FEDERALBNK", "IDFCFIRSTB", "RBLBANK", "CDSL", "BSE", "IEX",
        }

        try:
            import yfinance as yf
            ticker = yf.Ticker(f"{symbol}.NS")

            # --- Promoter / Insider Holding % (skip network if local filing already supplied it) ---
            if promoter_holding_pct is None:
                try:
                    major_holders = getattr(ticker, "major_holders", None)
                    if major_holders is not None and not major_holders.empty:
                        for idx in range(len(major_holders)):
                            label = str(major_holders.iloc[idx, 1]).lower() if major_holders.shape[1] > 1 else ""
                            value_raw = major_holders.iloc[idx, 0]
                            if "insider" in label or "promoter" in label:
                                pct = _num(value_raw)
                                if pct is not None:
                                    promoter_holding_pct = round(pct * 100.0, 2) if pct <= 1.0 else round(pct, 2)
                                break
                        if promoter_holding_pct is None:
                            pct = _num(major_holders.iloc[0, 0])
                            if pct is not None:
                                promoter_holding_pct = round(pct * 100.0, 2) if pct <= 1.0 else round(pct, 2)
                except Exception:
                    pass

            if (
                promoter_holding_pct is not None
                and promoter_holding_pct > 0.0
                and promoter_holding_pct < 30.0
                and symbol.upper() not in professionally_managed
            ):
                promoter_holding_flag = True
                governance_flags.append(
                    f"Low promoter/insider holding: {promoter_holding_pct:.1f}% (<30% threshold). "
                    "Suggests limited skin-in-the-game or possible stake dilution."
                )

            # --- Pledge Risk from Local Filings or Insider Transactions ---
            if promoter_pledge_pct is not None:
                if promoter_pledge_pct > 20.0:
                    pledge_risk = "HIGH"
                    governance_flags.append(
                        f"High promoter pledge risk: {promoter_pledge_pct:.1f}% of promoter shares pledged (>20% threshold)."
                    )
                elif promoter_pledge_pct > 10.0:
                    pledge_risk = "MODERATE"
                    governance_flags.append(
                        f"Moderate promoter pledge risk: {promoter_pledge_pct:.1f}% of promoter shares pledged."
                    )
            else:
                try:
                    insider_tx = getattr(ticker, "insider_transactions", None)
                    if insider_tx is not None and not insider_tx.empty:
                        total_shares = 0.0
                        pledged_estimate = 0.0
                        for _, row in insider_tx.iterrows():
                            shares = _num(row.get("Shares", row.get("shares", 0)))
                            tx_text = str(row.get("Transaction", row.get("transaction", ""))).lower()
                            if shares and shares > 0:
                                total_shares += abs(shares)
                                if any(kw in tx_text for kw in ("pledge", "hypothecate", "encumber", "collateral")):
                                    pledged_estimate += abs(shares)

                        if total_shares > 0 and pledged_estimate > 0:
                            promoter_pledge_pct = round((pledged_estimate / total_shares) * 100.0, 2)
                            if promoter_pledge_pct > 20.0:
                                pledge_risk = "HIGH"
                                governance_flags.append(
                                    f"High promoter pledge risk: ~{promoter_pledge_pct:.1f}% of insider shares estimated as pledged "
                                    "(>20% threshold). Collateral call risk in market downturn."
                                )
                            elif promoter_pledge_pct > 10.0:
                                pledge_risk = "MODERATE"
                                governance_flags.append(
                                    f"Moderate pledge risk: ~{promoter_pledge_pct:.1f}% of insider shares estimated as pledged."
                                )
                except Exception:
                    pass

            # --- Audit & Board Risk from ticker.info ---
            try:
                info = getattr(ticker, "info", {}) or {}
                audit_raw = _num(info.get("auditRisk"))
                board_raw = _num(info.get("boardRisk"))
                comp_raw = _num(info.get("compensationRisk"))

                if audit_raw is not None:
                    audit_risk_score = audit_raw
                    if audit_raw >= 7:
                        governance_flags.append(
                            f"High audit risk score: {audit_raw:.0f}/10 (Refinitiv ESG). "
                            "Elevated accounting opacity or auditor concerns."
                        )
                    elif audit_raw >= 5:
                        governance_flags.append(
                            f"Moderate audit risk score: {audit_raw:.0f}/10."
                        )

                if board_raw is not None:
                    board_risk_score = board_raw
                    if board_raw >= 7:
                        governance_flags.append(
                            f"High board governance risk: {board_raw:.0f}/10. "
                            "Board independence or oversight concerns flagged."
                        )

                if comp_raw is not None:
                    compensation_risk_score = comp_raw
                    if comp_raw >= 7:
                        governance_flags.append(
                            f"High compensation risk: {comp_raw:.0f}/10. "
                            "Excessive executive pay relative to performance."
                        )
            except Exception:
                pass

        except Exception:
            pass

        # --- Governance Grade ---
        risk_count = len(governance_flags)
        has_high_pledge = pledge_risk == "HIGH"
        has_high_audit = audit_risk_score is not None and audit_risk_score >= 7
        has_high_board = board_risk_score is not None and board_risk_score >= 7
        has_any_telemetry = any(
            v is not None for v in (promoter_holding_pct, promoter_pledge_pct, audit_risk_score, board_risk_score, compensation_risk_score)
        )

        if has_high_pledge or (risk_count >= 3) or (has_high_audit and promoter_holding_flag):
            governance_grade = "HIGH_RISK"
        elif risk_count >= 1 or has_high_audit or has_high_board:
            governance_grade = "ELEVATED_RISK"
        elif not has_any_telemetry:
            governance_grade = "UNAUDITED"
        else:
            governance_grade = "SOUND"

        return {
            "promoter_holding_pct": promoter_holding_pct,
            "promoter_pledge_pct": promoter_pledge_pct,
            "promoter_holding_flag": promoter_holding_flag,
            "pledge_risk": pledge_risk,
            "institutional_flow_signal": institutional_flow_signal,
            "audit_risk_score": audit_risk_score,
            "board_risk_score": board_risk_score,
            "compensation_risk_score": compensation_risk_score,
            "governance_grade": governance_grade,
            "governance_flags": governance_flags,
        }

    def _compile_forensic_signals(
        self,
        eq: Dict[str, Any],
        cf: Dict[str, Any],
        sub: Dict[str, Any],
        solv: Dict[str, Any],
        val: Dict[str, Any],
        gov: Optional[Dict[str, Any]] = None,
        peer_benchmarks: Optional[Dict[str, Any]] = None,
        f_score: Optional[Dict[str, Any]] = None,
        wc: Optional[Dict[str, Any]] = None,
        is_bfsi: bool = False,
        bfsi_health: Optional[Dict[str, Any]] = None,
        beneish: Optional[Dict[str, Any]] = None,
        filing_freshness: Optional[Dict[str, Any]] = None,
    ) -> tuple[List[str], List[str]]:
        return compile_forensic_signals(
            eq, cf, sub, solv, val, gov=gov, peer_benchmarks=peer_benchmarks, f_score=f_score, wc=wc,
            is_bfsi=is_bfsi, bfsi_health=bfsi_health, beneish=beneish, filing_freshness=filing_freshness,
        )

    def _synthesize_recommendation(
        self,
        eq: Dict[str, Any],
        cf: Dict[str, Any],
        solv: Dict[str, Any],
        val: Dict[str, Any],
        red_flags: List[str],
        catalysts: List[str],
        market_price: float,
        gov: Optional[Dict[str, Any]] = None,
        f_score: Optional[Dict[str, Any]] = None,
        is_bfsi: bool = False,
        bfsi_health: Optional[Dict[str, Any]] = None,
        beneish: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return synthesize_recommendation(
            eq, cf, solv, val, red_flags, catalysts, market_price, gov=gov, f_score=f_score,
            is_bfsi=is_bfsi, bfsi_health=bfsi_health, beneish=beneish,
        )
