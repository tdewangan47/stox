/**
 * Stocks store using Angular signals.
 * Provides reactive state management for stocks, quotes, and UI filters.
 */

import { Stock } from '../models/stock.model';
import { Company } from '../models/company.model';
import { signal, computed } from '@angular/core';
import { ApiService } from '../services/api.service';
import { verdictToBucket, VerdictBucket, getStockBucket } from '../utils/verdict';

export type HorizonStrategy = 'ALL' | 'SHORT' | 'LONG';
export type StockUniverse = 'curated' | 'midcap250' | 'all_nse' | 'catalog';

export interface TagTreeGroup {
  id: string;
  label: string;
  children: { tag: string; count: number }[];
}

interface StocksStoreState {
  stocks: Stock[];
  loading: boolean;
  error: string | null;
  lastUpdated: Date | null;
  selectedSymbol: string | null;
  adHocStock: Stock | null;
  horizonStrategy: HorizonStrategy;
  activeUniverse: StockUniverse;
  filter: {
    tags: string[];
    sector: string | null;
    verdict: VerdictBucket | null;
    search: string;
  };
}

const initialState: StocksStoreState = {
  stocks: [],
  loading: false,
  error: null,
  lastUpdated: null,
  selectedSymbol: null,
  adHocStock: null,
  horizonStrategy: 'ALL',
  activeUniverse: 'catalog',
  filter: {
    tags: [],
    sector: null,
    verdict: null,
    search: ''
  }
};

class StocksStore {
  private state = signal<StocksStoreState>(initialState);
  private loadSeq = 0;
  private refreshInFlight = false;
  private refreshQueued = false;
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  private lastRefreshAt = 0;

  // Expose individual signals for fine-grained reactivity
  stocks = computed(() => this.state().stocks);
  loading = computed(() => this.state().loading);
  error = computed(() => this.state().error);
  selectedSymbol = computed(() => this.state().selectedSymbol);
  horizonStrategy = computed(() => this.state().horizonStrategy);
  activeUniverse = computed(() => this.state().activeUniverse);
  filter = computed(() => this.state().filter);

  // Derived count of stocks with live price (available)
  availableCount = computed(() =>
    this.state().stocks.filter(s => s?.price_info?.price != null).length);

  horizonCounts = computed(() => {
    const stocks = this.state().stocks;
    let shortCount = 0;
    let longCount = 0;

    for (const s of stocks) {
      const v = (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase();
      if (v.includes('BUY') || v.includes('ACCUMULATE')) {
        shortCount++;
      }
      const lt = s.long_term_signal || s.synth_output?.structured_signal?.long_term_signal;
      if (lt?.is_top_wealth_pick) {
        longCount++;
      }
    }

    return {
      all: stocks.length,
      short: shortCount,
      long: longCount
    };
  });

  // Derived computations
  availableTags = computed(() => {
    const counts = new Map<string, number>();
    for (const stock of this.state().stocks) {
      for (const t of stock.tags ?? []) {
        counts.set(t, (counts.get(t) ?? 0) + 1);
      }
    }
    const preferred = ['Watchlist', 'Nifty 100', 'Midcap 100'];
    return Array.from(counts.entries())
      .map(([tag, count]) => ({ tag, count }))
      .sort((a, b) => {
        const ia = preferred.indexOf(a.tag);
        const ib = preferred.indexOf(b.tag);
        if (ia !== -1 && ib !== -1) return ia - ib;
        if (ia !== -1) return -1;
        if (ib !== -1) return 1;
        return a.tag.localeCompare(b.tag);
      });
  });

  tagTree = computed<TagTreeGroup[]>(() => {
    const stocks = this.state().stocks;
    const tagCounts = new Map<string, number>();
    const tagSectors = new Map<string, Map<string, number>>();

    for (const stock of stocks) {
      const sec = (stock.sector || '').trim() || 'Other';
      for (const t of stock.tags ?? []) {
        tagCounts.set(t, (tagCounts.get(t) ?? 0) + 1);
        let secMap = tagSectors.get(t);
        if (!secMap) {
          secMap = new Map<string, number>();
          tagSectors.set(t, secMap);
        }
        secMap.set(sec, (secMap.get(sec) ?? 0) + 1);
      }
    }

    const indexTags = new Set([
      'Watchlist', 'Nifty 50', 'Nifty 100', 'Nifty 200', 'Nifty 500',
      'Midcap 100', 'Midcap 150', 'Midcap 250', 'Smallcap 100', 'Smallcap 250'
    ]);
    const indexOrder = ['Watchlist', 'Nifty 50', 'Nifty 100', 'Midcap 100', 'Midcap 250'];

    const indicesGroup: { tag: string; count: number }[] = [];
    const themesGroup: { tag: string; count: number }[] = [];
    const sectorGroups = new Map<string, { tag: string; count: number }[]>();

    for (const [tag, count] of tagCounts.entries()) {
      if (indexTags.has(tag) || /^(Nifty|Midcap|Smallcap|Sensex|Watchlist)/i.test(tag)) {
        indicesGroup.push({ tag, count });
        continue;
      }
      const secMap = tagSectors.get(tag)!;
      if (secMap.size >= 3) {
        themesGroup.push({ tag, count });
      } else {
        // Assign to the primary sector where this tag appears most
        let topSector = 'Other';
        let topCount = -1;
        for (const [sec, c] of secMap.entries()) {
          if (c > topCount) {
            topCount = c;
            topSector = sec;
          }
        }
        const arr = sectorGroups.get(topSector) ?? [];
        arr.push({ tag, count });
        sectorGroups.set(topSector, arr);
      }
    }

    const groups: TagTreeGroup[] = [];

    if (indicesGroup.length > 0) {
      indicesGroup.sort((a, b) => {
        const ia = indexOrder.indexOf(a.tag);
        const ib = indexOrder.indexOf(b.tag);
        if (ia !== -1 && ib !== -1) return ia - ib;
        if (ia !== -1) return -1;
        if (ib !== -1) return 1;
        return a.tag.localeCompare(b.tag);
      });
      groups.push({ id: 'indices', label: 'Indices & Lists', children: indicesGroup });
    }

    if (themesGroup.length > 0) {
      themesGroup.sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
      groups.push({ id: 'themes', label: 'Themes & Cross-Sector', children: themesGroup });
    }

    const sortedSectors = Array.from(sectorGroups.keys()).sort((a, b) => a.localeCompare(b));
    for (const sec of sortedSectors) {
      const children = sectorGroups.get(sec)!;
      children.sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
      groups.push({ id: `sector:${sec}`, label: sec, children });
    }

    return groups;
  });

  sectors = computed(() => {
    const sectors = new Set(this.state().stocks.map(s => s.sector).filter(Boolean));
    return Array.from(sectors).sort();
  });

  verdictCounts = computed(() => {
    const counts: { [key in VerdictBucket]: number } = {
      buy: 0,
      accumulate: 0,
      hold: 0,
      reduce: 0,
      sell: 0,
      pending: 0
    };

    for (const stock of this.state().stocks) {
      const bucket = getStockBucket(stock);
      counts[bucket]++;
    }

    return counts;
  });

  /**
   * Filtered and sorted stocks based on current filter state.
   */
  filteredStocks = computed(() => {
    const { filter, stocks, horizonStrategy } = this.state();
    let result = [...stocks];

    // Filter by Horizon Strategy (ALL, SHORT, LONG)
    if (horizonStrategy === 'SHORT') {
      result = result.filter(s => {
        const v = (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase();
        return v.includes('BUY') || v.includes('ACCUMULATE');
      });
    } else if (horizonStrategy === 'LONG') {
      result = result.filter(s => {
        const lt = s.long_term_signal || s.synth_output?.structured_signal?.long_term_signal;
        return !!lt?.is_top_wealth_pick;
      });
    }

    // Filter by tags (OR multiselect)
    if (filter.tags.length > 0) {
      const selected = new Set(filter.tags);
      result = result.filter(s => (s.tags ?? []).some(t => selected.has(t)));
    }

    // Filter by sector
    if (filter.sector) {
      result = result.filter(s => s.sector === filter.sector);
    }

    // Filter by verdict
    if (filter.verdict) {
      result = result.filter(s => getStockBucket(s) === filter.verdict);
    }

    // Filter by search (symbol or name)
    if (filter.search) {
      const q = filter.search.toLowerCase();
      result = result.filter(s =>
        s.symbol.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q)
      );
    }

    // Sort: stale first (if analysis exists), then by verdict bucket, then by symbol
    result.sort((a, b) => {
      if (a.is_stale !== b.is_stale) {
        return a.is_stale ? 1 : -1; // Not stale first
      }

      const aBucket = getStockBucket(a);
      const bBucket = getStockBucket(b);
      const bucketOrder: VerdictBucket[] = ['buy', 'accumulate', 'hold', 'reduce', 'sell', 'pending'];
      const aIdx = bucketOrder.indexOf(aBucket);
      const bIdx = bucketOrder.indexOf(bBucket);

      if (aIdx !== bIdx) {
        return aIdx - bIdx;
      }

      return a.symbol.localeCompare(b.symbol);
    });

    return result;
  });

  selectedStock = computed(() => {
    const sym = this.state().selectedSymbol;
    if (!sym) return null;
    const found = this.state().stocks.find(s => s.symbol === sym);
    if (found) return found;
    const adHoc = this.state().adHocStock;
    return adHoc && adHoc.symbol === sym ? adHoc : null;
  });

  // ---- Actions ----

  setStocks(stocks: Stock[]): void {
    this.updateState(s => ({
      ...s,
      stocks: [...stocks],
      loading: false,
      lastUpdated: new Date(),
      error: null
    }));
  }

  updateStock(symbol: string, updates: Partial<Stock>): void {
    this.updateState(s => ({
      ...s,
      stocks: s.stocks.map(stock =>
        stock.symbol === symbol ? { ...stock, ...updates } : stock
      )
    }));
  }

  setLoading(loading: boolean): void {
    this.updateState(s => ({ ...s, loading }));
  }

  setError(error: string | null): void {
    this.updateState(s => ({ ...s, error }));
  }

  isDetailPageMode(): boolean {
    try {
      return Boolean(new URLSearchParams(window.location.search).get('stock')?.trim());
    } catch {
      return false;
    }
  }

  openStockInNewTab(symbol: string, stock?: Stock | null): void {
    const sym = String(symbol || '').toUpperCase().trim();
    if (!sym) return;

    const resolved = stock ?? this.state().stocks.find(s => s.symbol === sym) ?? null;
    if (resolved) {
      try {
        localStorage.setItem(`stox_detail_stock_${sym}`, JSON.stringify(resolved));
      } catch {
        // Ignore storage errors
      }
    }

    const url = `${window.location.origin}${window.location.pathname}?stock=${encodeURIComponent(sym)}`;
    const win = window.open(url, '_blank');
    if (!win) {
      // Popup blocked fallback: open in-place
      this.updateState(s => ({
        ...s,
        selectedSymbol: sym,
        adHocStock: resolved ?? s.adHocStock,
      }));
    }
  }

  async loadSingleStockForDetailPage(symbol: string): Promise<void> {
    const sym = String(symbol || '').toUpperCase().trim();
    if (!sym) return;

    let cachedStock: Stock | null = null;
    try {
      const raw = localStorage.getItem(`stox_detail_stock_${sym}`);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && parsed.symbol === sym) {
          cachedStock = parsed as Stock;
        }
      }
    } catch {
      cachedStock = null;
    }

    if (cachedStock) {
      this.updateState(s => ({
        ...s,
        selectedSymbol: sym,
        adHocStock: cachedStock,
        loading: false,
      }));
    } else {
      this.setLoading(true);
    }

    try {
      const found = await ApiService.getStockDetail(sym);
      if (found && found.symbol) {
        try {
          localStorage.setItem(`stox_detail_stock_${sym}`, JSON.stringify(found));
        } catch {}
        this.updateState(s => ({
          ...s,
          selectedSymbol: sym,
          adHocStock: found,
          loading: false,
        }));
      } else if (!cachedStock) {
        this.updateState(s => ({
          ...s,
          error: `Stock ${sym} not found`,
          loading: false,
        }));
      }
    } catch (err: any) {
      if (!cachedStock) {
        this.updateState(s => ({
          ...s,
          error: err?.message || `Failed to load ${sym}`,
          loading: false,
        }));
      }
    }
  }

  selectSymbol(symbol: string | null): void {
    if (!symbol) {
      this.updateState(s => ({
        ...s,
        selectedSymbol: null,
        adHocStock: null,
      }));
      return;
    }
    const sym = String(symbol).toUpperCase().trim();
    if (!this.isDetailPageMode()) {
      this.openStockInNewTab(sym);
      return;
    }
    try {
      document.title = `${sym} — Stock Details | Stox`;
      const nextUrl = `${window.location.pathname}?stock=${encodeURIComponent(sym)}`;
      window.history.replaceState({}, '', nextUrl);
    } catch {}
    void this.loadSingleStockForDetailPage(sym);
  }

  selectStock(stock: Stock): void {
    if (!this.isDetailPageMode()) {
      this.openStockInNewTab(stock.symbol, stock);
      return;
    }
    this.updateState(s => ({
      ...s,
      selectedSymbol: stock.symbol,
      adHocStock: stock,
    }));
  }

  setTagsFilter(tags: string[]): void {
    this.updateState(s => ({ ...s, filter: { ...s.filter, tags: Array.from(new Set(tags)) } }));
  }

  toggleTagFilter(tag: string): void {
    this.updateState(s => {
      const exists = s.filter.tags.includes(tag);
      const next = exists ? s.filter.tags.filter(t => t !== tag) : [...s.filter.tags, tag];
      return { ...s, filter: { ...s.filter, tags: next } };
    });
  }

  clearTagsFilter(): void {
    this.updateState(s => ({ ...s, filter: { ...s.filter, tags: [] } }));
  }

  setHorizonStrategy(horizonStrategy: HorizonStrategy): void {
    this.updateState(s => ({ ...s, horizonStrategy }));
  }

  setActiveUniverse(activeUniverse: StockUniverse): void {
    this.updateState(s => ({ ...s, activeUniverse, filter: { tags: [], sector: null, verdict: null, search: '' }, selectedSymbol: null }));
  }

  private readCachedUniverse(universe: StockUniverse): Stock[] | null {
    try {
      const raw = localStorage.getItem(`stox_cache_stocks_${universe}`);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || !Array.isArray(parsed.stocks) || parsed.stocks.length === 0) return null;
      // Ignore snapshots older than 24 hours
      if (typeof parsed.ts === 'number' && Date.now() - parsed.ts > 24 * 60 * 60 * 1000) return null;
      return parsed.stocks as Stock[];
    } catch {
      return null;
    }
  }

  private writeCachedUniverse(universe: StockUniverse, stocks: Stock[]): void {
    try {
      if (!stocks || stocks.length === 0) return;
      localStorage.setItem(`stox_cache_stocks_${universe}`, JSON.stringify({ ts: Date.now(), stocks }));
    } catch {
      // Ignore storage quota / private mode errors
    }
  }

  async loadUniverse(universe: StockUniverse): Promise<void> {
    const seq = ++this.loadSeq;
    const cached = this.readCachedUniverse(universe);
    this.updateState(s => ({
      ...s,
      activeUniverse: universe,
      horizonStrategy: 'ALL',
      filter: { tags: [], sector: null, verdict: null, search: '' },
      selectedSymbol: null,
      stocks: cached ?? s.stocks,
      loading: !cached,
      error: null
    }));
    try {
      const stocks = await ApiService.getStocks(universe);
      if (seq !== this.loadSeq) return;
      const list = Array.isArray(stocks) ? stocks : [];
      this.setStocks(list);
      this.writeCachedUniverse(universe, list);
    } catch (err: any) {
      if (seq !== this.loadSeq) return;
      this.updateState(s => ({
        ...s,
        error: cached ? null : (err?.message || 'Failed to load stock universe'),
        loading: false
      }));
    } finally {
      if (seq === this.loadSeq) {
        this.setLoading(false);
      }
    }
  }

  /**
   * Coalesce rapid WebSocket events (e.g. bulk worker analysis_done bursts) into
   * at most one /api/stocks refresh per `minIntervalMs`, never overlapping in-flight requests.
   */
  scheduleRefresh(minIntervalMs = 5000): void {
    if (typeof document !== 'undefined' && document.hidden) {
      return;
    }
    if (this.refreshInFlight) {
      this.refreshQueued = true;
      return;
    }
    if (this.refreshTimer !== null) {
      return;
    }
    const elapsed = Date.now() - this.lastRefreshAt;
    const delay = elapsed >= minIntervalMs ? 800 : Math.max(800, minIntervalMs - elapsed);
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = null;
      void this.refreshCurrentUniverse();
    }, delay);
  }

  async refreshCurrentUniverse(): Promise<void> {
    if (this.refreshInFlight) {
      this.refreshQueued = true;
      return;
    }
    this.refreshInFlight = true;
    this.refreshQueued = false;
    const seq = ++this.loadSeq;
    const universe = this.state().activeUniverse;
    try {
      const stocks = await ApiService.getStocks(universe);
      if (seq !== this.loadSeq) return;
      const list = Array.isArray(stocks) ? stocks : [];
      this.setStocks(list);
      this.writeCachedUniverse(universe, list);
    } catch (err) {
      console.error('[StocksStore] Failed to refresh current universe:', err);
    } finally {
      this.lastRefreshAt = Date.now();
      this.refreshInFlight = false;
      if (this.refreshQueued) {
        this.refreshQueued = false;
        this.scheduleRefresh(5000);
      }
    }
  }

  setSectorFilter(sector: string | null): void {
    this.updateState(s => ({
      ...s,
      filter: { ...s.filter, sector }
    }));
  }

  setVerdictFilter(verdict: VerdictBucket | null): void {
    this.updateState(s => ({
      ...s,
      filter: { ...s.filter, verdict }
    }));
  }

  setSearchFilter(search: string): void {
    this.updateState(s => ({
      ...s,
      filter: { ...s.filter, search }
    }));
  }

  clearFilters(): void {
    this.updateState(s => ({
      ...s,
      filter: { tags: [], sector: null, verdict: null, search: '' }
    }));
  }

  reset(): void {
    this.updateState(() => initialState);
  }

  // ---- private ----

  private updateState(updater: (state: StocksStoreState) => StocksStoreState): void {
    this.state.update(s => updater(s));
  }
}

// Export singleton store
export const stocksStore = new StocksStore();
