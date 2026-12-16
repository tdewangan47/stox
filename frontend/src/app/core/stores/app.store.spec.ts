// Unit test for AppStore signal initialization

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AppStore } from './app.store';

// Mock fetch globally to prevent real network calls during test
beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({})
  } as Response));
});

describe('AppStore', () => {
  it('should have null status initially', () => {
    const store = new AppStore();
    expect(store.status()).toBeNull();
  });

  it('should have empty quotes array initially', () => {
    const store = new AppStore();
    expect(store.quotes()).toEqual([]);
  });
});
