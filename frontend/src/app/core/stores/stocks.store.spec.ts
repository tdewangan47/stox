import { beforeEach, describe, expect, it, vi } from 'vitest';
import { stocksStore } from './stocks.store';
import { ApiService } from '../services/api.service';
import type { Stock } from '../models/stock.model';

function makeStock(overrides: Partial<Stock> & { symbol: string }): Stock {
  return {
    symbol: overrides.symbol,
    name: overrides.name ?? `${overrides.symbol} Ltd`,
    sector: overrides.sector ?? 'IT',
    tags: overrides.tags ?? [],
    price_info: overrides.price_info ?? { price: 1000, prev_close: 990 },
    synth_output: overrides.synth_output ?? {
      structured_signal: {
        action_verdict: 'BUY',
        confidence_score: 75,
      },
    },
    ...overrides,
  } as Stock;
}

describe('StocksStore', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    stocksStore.clearFilters?.();
    stocksStore.setHorizonStrategy('ALL');
  });

  it('loads a universe and exposes stocks and availableCount', async () => {
    const sample = [
      makeStock({ symbol: 'TCS', sector: 'IT', price_info: { price: 3900, prev_close: 3850 } }),
      makeStock({ symbol: 'INFY', sector: 'IT', price_info: { price: 1500, prev_close: 1490 } }),
    ];
    vi.spyOn(ApiService, 'getStocks').mockResolvedValue(sample);

    await stocksStore.loadUniverse('curated');

    expect(stocksStore.activeUniverse()).toBe('curated');
    expect(stocksStore.loading()).toBe(false);
    expect(stocksStore.error()).toBeNull();
    expect(stocksStore.stocks().length).toBe(2);
    expect(stocksStore.availableCount()).toBe(2);
  });

  it('protects against stale out-of-order universe responses via loadSeq', async () => {
    let resolveFirst!: (val: Stock[]) => void;
    const firstPromise = new Promise<Stock[]>((res) => { resolveFirst = res; });
    const secondResult = [makeStock({ symbol: 'RELIANCE', sector: 'Energy' })];

    const spy = vi.spyOn(ApiService, 'getStocks');
    spy.mockReturnValueOnce(firstPromise);
    spy.mockResolvedValueOnce(secondResult);

    const p1 = stocksStore.loadUniverse('curated');
    const p2 = stocksStore.loadUniverse('midcap250');
    await p2;

    // Resolve the older request AFTER the newer one finished
    resolveFirst([makeStock({ symbol: 'STALE_SYM', sector: 'IT' })]);
    await p1;

    expect(stocksStore.activeUniverse()).toBe('midcap250');
    expect(stocksStore.stocks().map((s) => s.symbol)).toEqual(['RELIANCE']);
  });

  it('filters stocks by search query and sector', async () => {
    const sample = [
      makeStock({ symbol: 'HDFCBANK', name: 'HDFC Bank', sector: 'Banking' }),
      makeStock({ symbol: 'TCS', name: 'Tata Consultancy', sector: 'IT' }),
    ];
    vi.spyOn(ApiService, 'getStocks').mockResolvedValue(sample);
    await stocksStore.loadUniverse('catalog');

    stocksStore.setSearchFilter('hdfc');
    expect(stocksStore.filteredStocks().map((s) => s.symbol)).toEqual(['HDFCBANK']);

    stocksStore.setSearchFilter('');
    stocksStore.setSectorFilter('IT');
    expect(stocksStore.filteredStocks().map((s) => s.symbol)).toEqual(['TCS']);
  });
});
