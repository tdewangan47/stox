// Angular Signal Store for global UI state (quotes, status, etc.)

import { Injectable, signal, WritableSignal } from '@angular/core';
import { ApiService } from '../services/api.service';
import { wsService } from '../services/ws.service';
import { Quote, MacroRiskShieldResponse } from '../models/stock.model';
import { Status } from '../models/status.model';

@Injectable({
  providedIn: 'root',
})
export class AppStore {
  // Signals hold the latest values; components read them directly.
  readonly quotes: WritableSignal<Quote[]> = signal([]);
  readonly status: WritableSignal<Status | null> = signal(null);
  readonly ticker: WritableSignal<any> = signal(null);
  readonly bulletin: WritableSignal<any> = signal(null);
  readonly events: WritableSignal<any> = signal(null);
  readonly marketState: WritableSignal<string> = signal('');
  readonly marketOpen: WritableSignal<boolean> = signal(false);
  readonly riskShield: WritableSignal<MacroRiskShieldResponse | null> = signal(null);
  private quotesInFlight = false;
  private eventsInFlight = false;
  private riskShieldInFlight = false;

  constructor(private api: ApiService) {
    // Initial load once
    this.refreshStatus();
    this.refreshQuotes();
    this.refreshEvents();
    this.refreshRiskShield();

    // Push-first: refresh only when backend emits a change over WebSocket /ws
    wsService.on('quotes_updated', () => void this.refreshQuotes());
    wsService.on('events_updated', () => void this.refreshEvents());
    wsService.on('macro_updated', () => void this.refreshRiskShield());
    wsService.on('analysis_done', () => {
      void this.refreshStatus();
      void this.refreshEvents();
    });
    wsService.on('cache_invalidated', () => {
      void this.refreshStatus();
      void this.refreshQuotes();
    });

    // Fallback polling ONLY when WebSocket is disconnected and tab is visible
    setInterval(() => {
      if (wsService.isConnected()) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      void this.refreshStatus();
      void this.refreshQuotes();
      void this.refreshEvents();
      void this.refreshRiskShield();
    }, 120_000);
  }

  /** Refresh live Macro Risk Shield summary */
  async refreshRiskShield(): Promise<void> {
    if (this.riskShieldInFlight) return;
    this.riskShieldInFlight = true;
    try {
      const shield = await ApiService.getMacroRiskShield();
      this.riskShield.set(shield);
    } catch (e) {
      console.error('Failed to refresh macro risk shield', e);
    } finally {
      this.riskShieldInFlight = false;
    }
  }

  /** Refresh the server status and push into the signal */
  private async refreshStatus(): Promise<void> {
    try {
      const s = await this.api.getStatus();
      this.status.set(s);
      if (s?.bulletin) {
        this.bulletin.set(s.bulletin);
      }
    } catch (e) {
      console.error('Failed to refresh status', e);
    }
  }

  /** Refresh events data and push into the signal */
  private async refreshEvents(): Promise<void> {
    if (this.eventsInFlight) return;
    this.eventsInFlight = true;
    try {
      const data = await ApiService.getEvents();
      this.events.set(data);
    } catch (e) {
      console.error('Failed to refresh events', e);
    } finally {
      this.eventsInFlight = false;
    }
  }

  private async refreshQuotes(): Promise<void> {
    if (this.quotesInFlight) return;
    this.quotesInFlight = true;
    try {
      const resp = await ApiService.getQuotes();
      if (resp && resp.quotes) {
        // Convert the quotes map to an array for the signal
        const qArray: Quote[] = Object.values(resp.quotes);
        this.quotes.set(qArray);
      }
      if (typeof resp?.market_state === 'string') {
        this.marketState.set(resp.market_state);
      }
      if (typeof resp?.market_open === 'boolean') {
        this.marketOpen.set(resp.market_open);
      }
    } catch (e) {
      console.error('Failed to refresh quotes', e);
    } finally {
      this.quotesInFlight = false;
    }
  }
}
