import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { WebSocketService } from './ws.service';

describe('WebSocketService', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal('window', {
      location: { protocol: 'http:', host: 'localhost:4200' },
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
      setInterval: globalThis.setInterval.bind(globalThis),
      clearInterval: globalThis.clearInterval.bind(globalThis),
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('falls back to HTTP polling when /api/status reports ws_enabled=false', async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/status') {
        return Promise.resolve({
          ok: true,
          json: async () => ({ ws_enabled: false, status: 'ok' }),
        } as Response);
      }
      return Promise.resolve({
        ok: true,
        json: async () => ([]),
      } as Response);
    });
    vi.stubGlobal('fetch', fetchMock);

    const svc = new WebSocketService();
    const states: string[] = [];
    svc.onStateChange((s) => states.push(s));

    await svc.connect();

    expect(fetchMock).toHaveBeenCalledWith('/api/status');
    expect(states).toContain('connecting');
    expect(states[states.length - 1]).toBe('disconnected');

    svc.disconnect();
  });

  it('handles /api/status network failure gracefully without throwing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));

    const svc = new WebSocketService();
    await expect(svc.connect()).resolves.toBeUndefined();
    svc.disconnect();
  });
});
