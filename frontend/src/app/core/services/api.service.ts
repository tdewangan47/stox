/**
 * HTTP API client service.
 * Thin wrapper around fetch that adds CSRF headers and error handling.
 */

import { Injectable } from '@angular/core';
import {
  Stock,
  AccuracyReport,
  ChartData,
  ValuationChartData,
  ChartMode,
  QuotesResponse,
  SearchResult,
  QueueStatus,
  PatternPicksResponse,
  PreBreakoutResponse,
  MacroRiskShieldResponse,
  MarketScannerResponse,
  PortfolioResponse,
  FinancialStatementRow,
  TriggerCrossResponse
} from '../models/stock.model';

const API_BASE = '/api';
const CSRF_HEADER = 'X-Stox-Request';
const CSRF_VALUE = '1';

/**
 * Add CSRF headers to request options.
 */
function withCsrfHeaders(options: RequestInit = {}): RequestInit {
  const headers = new Headers(options.headers || {});
  headers.set(CSRF_HEADER, CSRF_VALUE);
  headers.set('Content-Type', 'application/json');
  return { ...options, headers };
}

/**
 * Generic fetch wrapper with error handling.
 */
async function fetchJson<T>(path: string, options?: RequestInit): Promise<T> {
  try {
    const response = await fetch(`${API_BASE}${path}`, options);
    if (!response.ok) {
      let detail = response.statusText;
      try {
        const body = await response.json();
        detail = body?.message || body?.error || detail;
      } catch {
        // Ignore parse failures on error responses
      }
      throw new Error(`HTTP ${response.status}: ${detail}`);
    }
    return await response.json();
  } catch (error) {
    console.error(`[API] Error fetching ${path}:`, error);
    throw error;
  }
}

@Injectable({
  providedIn: 'root' // <-- This makes it available globally
})
export class ApiService {
  /**
   * GET /api/ticker: Live ticker data.
   */
  static getTickerData(): Promise<any> {
    return fetchJson<any>('/ticker');
  }

  /**
   * GET /api/bulletin: Market bulletin text.
   */
  static getBulletin(): Promise<string> {
    return fetchJson<string>('/bulletin');
  }
  /**
   * GET /api/status: Server status, queue, macro.
   */
  getStatus(): Promise<any> {
    return fetchJson('/status');
  }

  /**
   * GET /api/stocks: All stocks with analysis and quotes. Supports ?universe=curated|midcap250|all_nse|catalog
   */
  static getStocks(universe: string = 'catalog'): Promise<Stock[]> {
    const u = universe || 'catalog';
    const params = `?universe=${encodeURIComponent(u)}&summary=1`;
    const resp = fetchJson<any>(`/stocks${params}`);
    return resp.then((r: any) => r || []);
  }

  /**
   * GET /api/stock/{symbol}: Full detailed payload for a single stock.
   */
  static getStockDetail(symbol: string): Promise<Stock> {
    return fetchJson<Stock>(`/stock/${encodeURIComponent(symbol.toUpperCase().trim())}`);
  }

  /**
   * GET /api/quotes: Current live quotes.
   */
  static getQuotes(): Promise<QuotesResponse> {
    return fetchJson<QuotesResponse>('/quotes');
  }

  /**
   * GET /api/accuracy: Prediction accuracy report.
   */
  static getAccuracy(): Promise<AccuracyReport> {
    return fetchJson<AccuracyReport>('/accuracy');
  }

  /**
   * GET /api/forensic-recommendation?symbol=XXX: Forensic analysis and due-diligence recommendation.
   */
  static getForensicRecommendation(symbol: string, price?: number): Promise<any> {
    const params = new URLSearchParams({ symbol });
    if (price) params.append('price', String(price));
    return fetchJson<any>(`/forensic-recommendation?${params}`);
  }

  /**
   * GET /api/history?symbol=XXX&days=365&interval=1d: Chart data for a stock.
   */
  static getHistory(symbol: string, days: number = 365, interval: string = '1d'): Promise<ChartData> {
    const params = new URLSearchParams({ symbol, days: String(days), interval });
    return fetchJson<ChartData>(`/history?${params}`);
  }

  /**
   * GET /api/valuation-chart?symbol=XXX&type=pe&days=1825: Screener-style valuation & sales/margin charts.
   */
  static getValuationChart(symbol: string, type: Exclude<ChartMode, 'price'>, days: number = 365): Promise<ValuationChartData> {
    const params = new URLSearchParams({ symbol, type, days: String(days) });
    return fetchJson<ValuationChartData>(`/valuation-chart?${params}`);
  }

  /**
   * GET /api/chart?symbol=XXX: Get candlestick data for modal.
   */
  static getChartData(symbol: string): Promise<ChartData> {
    return this.getHistory(symbol, 365, '1d');
  }

  /**
   * GET /api/events?symbol=XXX: Events for a stock or macro catalysts.
   */
  static getEvents(symbol?: string): Promise<any> {
    if (symbol) {
      return fetchJson(`/events?symbol=${encodeURIComponent(symbol)}`);
    }
    return fetchJson('/events');
  }

  /**
   * GET /api/search-symbol?q=ABC: Search for symbols.
   */
  static searchSymbol(query: string): Promise<SearchResult[]> {
    const params = new URLSearchParams({ q: query });
    return fetchJson<any>(`/search-symbol?${params}`).then((resp: any) => resp.results || []);
  }

  /**
   * POST /api/trigger: Manually trigger analysis of a stock.
   */
  static triggerAnalysis(symbol: string): Promise<any> {
    return fetchJson('/trigger', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({ symbol })
    }));
  }

  /**
   * POST /api/analyze-preview: Analyze any stock without adding it to the catalog.
   */
  static analyzePreview(symbol: string, name: string = '', sector: string = ''): Promise<any> {
    return fetchJson('/analyze-preview', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({ symbol, name, sector })
    }));
  }

  /**
   * GET /api/kite/status: Non-secret Kite Connect read-only session status.
   */
  static getKiteStatus(): Promise<any> {
    return fetchJson('/kite/status');
  }

  /**
   * POST /api/kite/session: Exchange Zerodha request_token for daily read-only access_token.
   */
  static exchangeKiteSession(requestToken: string, apiKey: string = '', apiSecret: string = ''): Promise<any> {
    const body: Record<string, string> = { request_token: requestToken };
    if (apiKey) body['api_key'] = apiKey;
    if (apiSecret) body['api_secret'] = apiSecret;
    return fetchJson('/kite/session', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify(body)
    }));
  }

  /**
   * POST /api/add-symbol: Add a symbol to the watchlist.
   */
  static addSymbol(
    symbol: string,
    name: string,
    sector: string,
    exchange: string = 'NSE',
    subSector: string = '',
    tags?: string[],
  ): Promise<any> {
    const payload: Record<string, any> = { symbol, name, sector, exchange };
    if (subSector.trim()) {
      payload['sub_sector'] = subSector.trim();
    }
    if (tags && tags.length > 0) {
      payload['tags'] = tags;
    }
    return fetchJson('/add-symbol', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify(payload)
    }));
  }

  /**
   * POST /api/remove-symbol: Remove a symbol from the watchlist.
   */
  static removeSymbol(symbol: string): Promise<any> {
    return fetchJson('/remove-symbol', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({ symbol })
    }));
  }

  /**
   * POST /api/trigger: Trigger re-analysis of a specific stock (alias for triggerAnalysis).
   */
  static reAnalyzeStock(symbol: string): Promise<any> {
    return this.triggerAnalysis(symbol);
  }

  /**
   * GET /api/patterns/top: Pattern screener — top stocks by chart pattern signals.
   * Queries all analyzed stocks (not just watchlist).
   */
  static getPatternPicks(minUpside: number = 0): Promise<PatternPicksResponse> {
    const params = minUpside > 0 ? `?min_upside=${minUpside}` : '';
    return fetchJson<PatternPicksResponse>(`/patterns/top${params}`);
  }

  /**
   * GET /api/patterns/pre-breakout: Forming bullish patterns before breakout with 4-week projections.
   */
  static getPreBreakoutPicks(
    universe: string = 'monitored',
    limit: number = 60,
    includeFresh: boolean = true,
    highConviction: boolean = true
  ): Promise<PreBreakoutResponse> {
    const params = new URLSearchParams({
      universe,
      limit: String(limit),
      include_fresh: includeFresh ? '1' : '0',
      high_conviction: highConviction ? '1' : '0',
    });
    return fetchJson<PreBreakoutResponse>(`/patterns/pre-breakout?${params}`);
  }

  /**
   * GET /api/fundamental-picks: Top 10 fundamental compounders scored on 8 dimensions.
   */
  static getFundamentalPicks(universe: string = 'curated', forceRefresh: boolean = false): Promise<any> {
    const q: string[] = [];
    if (universe && universe !== 'curated') {
      q.push(`universe=${encodeURIComponent(universe)}`);
    }
    if (forceRefresh) {
      q.push('refresh=1');
    }
    const params = q.length ? `?${q.join('&')}` : '';
    return fetchJson<any>(`/fundamental-picks${params}`);
  }

  /**
   * GET /api/alerts/auto: Automatic breakout, near-pivot, and invalidation alerts.
   */
  static getAutoBreakoutAlerts(): Promise<{
    checked_at: string;
    total: number;
    triggered_count: number;
    near_pivot_count: number;
    invalidated_count: number;
    alerts: Array<{
      id: string;
      symbol: string;
      name: string;
      sector: string;
      event: 'BREAKOUT_TRIGGERED' | 'NEAR_PIVOT' | 'INVALIDATED';
      severity: string;
      pattern_name: string;
      ltp: number;
      entry_trigger: number;
      stop_loss: number | null;
      target_price: number | null;
      distance_to_pivot_pct: number;
      risk_reward: number | null;
      message: string;
    }>;
  }> {
    return fetchJson('/alerts/auto');
  }

  /**
   * GET /api/macro-risk-shield: Macro risk tier, playbook, defensive sectors, and per-holding shields.
   */
  static getMacroRiskShield(): Promise<MacroRiskShieldResponse> {
    return fetchJson<MacroRiskShieldResponse>('/macro-risk-shield');
  }

  /**
   * GET /api/market-scanner: Latest outside-watchlist momentum & strength leaders.
   */
  static getMarketScanner(): Promise<MarketScannerResponse> {
    return fetchJson<MarketScannerResponse>('/market-scanner');
  }

  /**
   * POST /api/market-scanner/scan: Triggers a fresh background market scan.
   */
  static triggerMarketScan(): Promise<{ status: string; message?: string }> {
    return fetchJson<{ status: string; message?: string }>('/market-scanner/scan', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({})
    }));
  }

  /**
   * GET /api/portfolio: Read-only portfolio diagnostics and holdings breakdown.
   */
  static getPortfolio(): Promise<PortfolioResponse> {
    return fetchJson<PortfolioResponse>('/portfolio');
  }

  /**
   * GET /api/financial/{ticker}/{type}: Audited financial statement rows.
   */
  static getFinancialStatement(ticker: string, type: 'income' | 'balance' | 'cashflow'): Promise<FinancialStatementRow[]> {
    return fetchJson<FinancialStatementRow[]>(`/financial/${encodeURIComponent(ticker)}/${type}`);
  }

  /**
   * GET /api/sector-research: List saved LLM sector research runs.
   */
  static listSectorResearch(): Promise<{ runs: any[] }> {
    return fetchJson<{ runs: any[] }>('/sector-research');
  }

  /**
   * POST /api/sector-research: Run Gemini sector research + existing Stox stock analysis.
   */
  static runSectorResearch(sector: string, useSearch: boolean = false): Promise<any> {
    return fetchJson<any>('/sector-research', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({ sector, use_search: useSearch })
    }));
  }

  /**
   * GET /api/sector-research/{id}: Get full value-chain breakdown & ranked stocks.
   */
  static getSectorResearch(runId: number): Promise<any> {
    return fetchJson<any>(`/sector-research/${runId}`);
  }

  /**
   * POST /api/sector-research/{id}/rescore: Re-score stored tickers using existing Stox tools.
   */
  static rescoreSectorResearch(runId: number): Promise<any> {
    return fetchJson<any>(`/sector-research/${runId}/rescore`, withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({})
    }));
  }

  /**
   * POST /api/sector-research/{id}/delete: Delete a saved sector research run.
   */
  static deleteSectorResearch(runId: number): Promise<any> {
    return fetchJson<any>(`/sector-research/${runId}/delete`, withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({})
    }));
  }

  /**
   * GET /api/signal-history: Daily history of what the system said per stock + outcome since the call.
   */
  static getSignalHistory(days: number = 60, category: string = 'all', symbol: string = ''): Promise<any> {
    const params = new URLSearchParams({ days: String(days), category });
    if (symbol) params.set('symbol', symbol);
    return fetchJson<any>(`/signal-history?${params.toString()}`);
  }

  /**
   * GET /api/triggers/crossed?universe=...: Automated trigger-crossed breakout alerts.
   */
  static getTriggeredBreakouts(universe: string = 'monitored'): Promise<TriggerCrossResponse> {
    const params = new URLSearchParams({ universe });
    return fetchJson<TriggerCrossResponse>(`/triggers/crossed?${params.toString()}`);
  }

  /**
   * POST /api/tags/update: Add, remove, or set logical tags on symbols.
   */
  static updateSymbolTags(payload: {
    symbols: string[];
    add_tags?: string[];
    remove_tags?: string[];
    set_tags?: string[];
  }): Promise<any> {
    return fetchJson<any>('/tags/update', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify(payload)
    }));
  }

  /**
   * POST /api/tags/delete: Remove a tag from all symbols in symbols.json.
   */
  static deleteTag(tag: string): Promise<any> {
    return fetchJson<any>('/tags/delete', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({ tag })
    }));
  }

  /**
   * GET /api/catalysts/early-warning: List scored corporate catalysts.
   */
  static getCatalystEarlyWarning(tier: string = '', symbol: string = ''): Promise<{ events: any[]; count: number }> {
    const params = new URLSearchParams();
    if (tier) params.set('tier', tier);
    if (symbol) params.set('symbol', symbol);
    const qs = params.toString();
    return fetchJson<{ events: any[]; count: number }>(`/catalysts/early-warning${qs ? '?' + qs : ''}`);
  }

  /**
   * POST /api/catalysts/scan: Fetch primary NSE/BSE/PIB feeds, score & fuse pre-breakout signals.
   */
  static scanCatalysts(): Promise<any> {
    return fetchJson<any>('/catalysts/scan', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify({})
    }));
  }

  /**
   * POST /api/catalysts/analyze: Deterministically score a custom announcement.
   */
  static analyzeCatalyst(payload: { symbol: string; title: string; summary?: string; source?: string; annual_revenue_cr?: number | null }): Promise<any> {
    return fetchJson<any>('/catalysts/analyze', withCsrfHeaders({
      method: 'POST',
      body: JSON.stringify(payload)
    }));
  }

  /**
   * GET /api/catalysts/backtest: Historical catalyst backtest summary.
   */
  static getCatalystBacktest(): Promise<any> {
    return fetchJson<any>('/catalysts/backtest');
  }

  /**
   * GET /api/activity-feed?since_id=0&limit=60: Live tool change feed.
   */
  static getActivityFeed(sinceId: number = 0, limit: number = 60): Promise<{ events: any[]; latest_id: number }> {
    return fetchJson<{ events: any[]; latest_id: number }>(`/activity-feed?since_id=${sinceId}&limit=${limit}`);
  }

  /**
   * GET /api/swing-5d: Top 5 daily 5-session momentum setups + optional walk-forward backtest.
   */
  static getSwing5d(universe: string = 'midcap250', includeBacktest: boolean = false): Promise<Swing5dResponse> {
    const params = new URLSearchParams({
      universe,
      limit: '5',
      backtest: includeBacktest ? '1' : '0',
    });
    return fetchJson<Swing5dResponse>(`/swing-5d?${params.toString()}`);
  }

  /**
   * GET /api/btst-2pm: 2:00 PM IST Next-Day Momentum (BTST) scanner.
   */
  static getBtst2pm(universe: string = 'midcap250', refresh: boolean = false, limit: number = 12): Promise<BtstResponse> {
    const params = new URLSearchParams({
      universe,
      limit: String(limit),
      refresh: refresh ? '1' : '0',
    });
    return fetchJson<BtstResponse>(`/btst-2pm?${params.toString()}`);
  }
}

export interface BtstPick {
  symbol: string;
  name: string;
  sector: string;
  verdict: 'BTST BUY' | 'BTST WATCH';
  btst_score: number;
  entry_price: number;
  target_price: number;
  stop_loss: number;
  expected_next_day_pct: number;
  risk_pct: number;
  rr_ratio: number;
  day_change_pct: number;
  clv_pct: number;
  rvol: number;
  ud_ratio: number;
  rsi_14: number;
  atr_pct: number;
  avg_daily_turnover_cr: number;
  live_quote_used: boolean;
  reasons: string[];
}

export interface BtstResponse {
  universe: string;
  as_of_date: string;
  scan_time_ist: string;
  window_status: 'ACTIVE_2PM_WINDOW' | 'PRE_2PM_PREVIEW' | 'AFTER_HOURS_NEXT_DAY';
  window_label: string;
  scanned_count: number;
  qualified_count: number;
  buy_count: number;
  picks: BtstPick[];
}

export interface Swing5dResearchCheck {
  check: string;
  status: 'PASS' | 'CAUTION' | 'FAIL' | 'SKIP';
  detail: string;
}

export interface Swing5dPick {
  symbol: string;
  name?: string;
  sector?: string;
  as_of_date: string;
  verdict: 'BUY (5D SWING)' | 'WATCHLIST' | 'REJECTED';
  setup_score: number;
  deep_research_score: number;
  deep_research_passed: boolean;
  entry_price: number;
  breakout_trigger: number;
  target_price: number;
  stop_loss: number;
  upside_pct: number;
  risk_pct: number;
  rr_ratio: number;
  atr_pct: number;
  rvol: number;
  ud_ratio: number;
  rsi_14: number;
  rs_20d: number;
  reasons: string[];
  research_checks: Swing5dResearchCheck[];
  cautions: string[];
  blockers: string[];
  research_summary: string;
}

export interface Swing5dBacktest {
  universe: string;
  lookback_days: number;
  eval_date_range?: [string, string];
  eval_trading_days?: number;
  skipped_bearish_days?: number;
  min_score: number;
  total_trades: number;
  hit_target: number;
  hit_stop: number;
  expired: number;
  target_hit_rate_pct: number;
  positive_trade_rate_pct: number;
  avg_return_pct: number;
  avg_win_pct: number;
  avg_loss_pct: number;
  profit_factor: number;
  expectancy_pct: number;
  threshold_sensitivity?: Array<{
    min_score: number;
    total_trades: number;
    hit_target: number;
    hit_stop: number;
    target_hit_rate_pct: number;
    positive_trade_rate_pct: number;
    profit_factor: number;
    expectancy_pct: number;
  }>;
}

export interface Swing5dResponse {
  universe: string;
  as_of_date: string | null;
  scanned_count: number;
  qualified_count: number;
  buy_count?: number;
  market_regime: string;
  breadth_pct: number;
  picks: Swing5dPick[];
  backtest?: Swing5dBacktest;
}

export const apiService = ApiService;
