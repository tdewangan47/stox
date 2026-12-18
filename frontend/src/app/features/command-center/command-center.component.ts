/**
 * Today's Command Center: Single-screen daily briefing & data health overview.
 * Surfaces: Data Freshness, Market Pulse (Nifty/Sensex/BankNifty), Verdict Upgrades,
 * Fresh Corporate Catalysts, and Top Daily Movers — all clickable to open stock detail.
 */

import { Component, OnInit, signal, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { stocksStore } from '../../core/stores/stocks.store';

interface CommandCenterResponse {
  generated_at: string;
  data_health: {
    total_active_stocks: number;
    analyzed_today_count: number;
    latest_analysis_at: string | null;
    quotes_total: number;
    quotes_fresh_today: number;
    latest_quote_at: string | null;
    catalyst_count: number;
    latest_catalyst_at: string | null;
  };
  market_pulse: {
    nifty_50?: any;
    sensex?: any;
    bank_nifty?: any;
    advancing_sectors?: number;
    declining_sectors?: number;
    top_sectors?: any[];
    bottom_sectors?: any[];
    sector_indices?: Array<{
      sector?: string;
      index_name: string;
      ticker: string;
      level: number | null;
      day_change_pct: number | null;
      date?: string;
    }>;
  };
  fresh_catalysts: Array<{
    symbol: string;
    company_name: string;
    title: string;
    category: string;
    tier: string;
    total_score: number | null;
    announced_at: string | null;
  }>;
  verdict_changes: Array<{
    symbol: string;
    old_verdict: string;
    new_verdict: string;
    confidence_pct: number | null;
    prev_confidence_pct: number | null;
    price: number | null;
    as_of_date: string;
    chart_pattern: string | null;
  }>;
  top_gainers: Array<{
    symbol: string;
    name: string;
    ltp: number;
    prev_close: number;
    change_pct: number;
  }>;
  top_losers: Array<{
    symbol: string;
    name: string;
    ltp: number;
    prev_close: number;
    change_pct: number;
  }>;
}

@Component({
  selector: 'app-command-center',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="cc-wrap">
      <div class="cc-header">
        <div>
          <h2 class="cc-title">🧭 Today's Command Center</h2>
          <div class="cc-sub">Single-screen daily briefing — what changed today, fresh catalysts, and data freshness</div>
        </div>
        <button type="button" class="cc-refresh-btn" [disabled]="loading()" (click)="load()">
          {{ loading() ? '⏳ Refreshing…' : '🔄 Refresh Briefing' }}
        </button>
      </div>

      @if (error()) {
        <div class="cc-error">⚠️ {{ error() }}</div>
      } @else if (data(); as d) {
        <!-- 1. Data Health Strip -->
        <div class="health-grid">
          <div class="h-card" [class.h-warn]="d.data_health.analyzed_today_count < d.data_health.total_active_stocks * 0.5">
            <div class="h-label">📊 Analyzed Today</div>
            <div class="h-val">{{ d.data_health.analyzed_today_count }} / {{ d.data_health.total_active_stocks }}</div>
            <div class="h-sub">Latest: {{ shortTs(d.data_health.latest_analysis_at) }}</div>
          </div>
          <div class="h-card" [class.h-warn]="d.data_health.quotes_fresh_today === 0">
            <div class="h-label">💹 Quotes Fresh Today</div>
            <div class="h-val">{{ d.data_health.quotes_fresh_today }} / {{ d.data_health.quotes_total }}</div>
            <div class="h-sub">Latest: {{ shortTs(d.data_health.latest_quote_at) }}</div>
          </div>
          <div class="h-card">
            <div class="h-label">🔥 Catalyst Filings</div>
            <div class="h-val">{{ d.data_health.catalyst_count }} tracked</div>
            <div class="h-sub">Last scan: {{ shortTs(d.data_health.latest_catalyst_at) }}</div>
          </div>
        </div>

        <!-- 2. Market Pulse -->
        @if (d.market_pulse.nifty_50 || d.market_pulse.sensex || d.market_pulse.bank_nifty) {
          <div class="cc-section">
            <div class="sec-title">📈 Market Pulse (Nifty 50, Sensex &amp; Bank Nifty)</div>
            <div class="pulse-row">
              @for (idx of [d.market_pulse.nifty_50, d.market_pulse.sensex, d.market_pulse.bank_nifty]; track $index) {
                @if (idx) {
                  <div class="pulse-card">
                    <div class="p-name">{{ idx.index_name }} <span class="p-tkr">{{ idx.ticker }}</span></div>
                    <div class="p-lvl">{{ idx.level !== null ? (idx.level | number:'1.2-2') : '—' }}</div>
                    <div class="p-chg" [class.pos]="(idx.day_change_pct ?? 0) >= 0" [class.neg]="(idx.day_change_pct ?? 0) < 0">
                      {{ idx.day_change_pct !== null ? ((idx.day_change_pct >= 0 ? '+' : '') + idx.day_change_pct.toFixed(2) + '%') : '—' }}
                      @if (idx.date) { <span class="p-dt">({{ idx.date }})</span> }
                    </div>
                  </div>
                }
              }
            </div>
          </div>
        }

        <!-- 2b. All Sectoral Indices Status for the Day -->
        @if (d.market_pulse.sector_indices && d.market_pulse.sector_indices.length > 0) {
          <div class="cc-section">
            <div class="sec-head-row">
              <div class="sec-title">🏭 All Sectoral Indices — Today's Status</div>
              <div class="sec-breadth">
                <span class="sb-pill sb-up">▲ {{ d.market_pulse.advancing_sectors ?? 0 }} Advancing</span>
                <span class="sb-pill sb-dn">▼ {{ d.market_pulse.declining_sectors ?? 0 }} Declining</span>
              </div>
            </div>
            <div class="sector-idx-grid">
              @for (s of d.market_pulse.sector_indices; track s.ticker || s.index_name) {
                <div class="sec-idx-card" [class.sec-pos]="(s.day_change_pct ?? 0) > 0" [class.sec-neg]="(s.day_change_pct ?? 0) < 0">
                  <div class="sec-idx-top">
                    <span class="sec-idx-name">{{ s.index_name || s.sector }}</span>
                    <span class="sec-idx-chg" [class.pos]="(s.day_change_pct ?? 0) >= 0" [class.neg]="(s.day_change_pct ?? 0) < 0">
                      {{ s.day_change_pct !== null ? ((s.day_change_pct >= 0 ? '+' : '') + s.day_change_pct.toFixed(2) + '%') : '—' }}
                    </span>
                  </div>
                  <div class="sec-idx-bot">
                    <span class="sec-idx-lvl">{{ s.level !== null ? (s.level | number:'1.2-2') : '—' }}</span>
                    @if (s.date) {
                      <span class="sec-idx-dt">{{ s.date }}</span>
                    }
                  </div>
                </div>
              }
            </div>
          </div>
        }

        <!-- 3. Two-Column Grid: Verdict Changes + Fresh Catalysts -->
        <div class="cc-two-col">
          <div class="cc-card">
            <div class="sec-title">⚡ Verdict Changes Since Previous Snapshot</div>
            @if (d.verdict_changes.length === 0) {
              <div class="empty-msg">No verdict changes detected yet.</div>
            } @else {
              <div class="list-rows">
                @for (v of d.verdict_changes; track v.symbol) {
                  <button type="button" class="list-row" (click)="openStock(v.symbol)">
                    <span class="lr-sym">{{ v.symbol }}</span>
                    <span class="lr-delta">
                      <span class="v-old">{{ v.old_verdict }}</span>
                      →
                      <span class="v-new" [class.pos]="v.new_verdict.includes('BUY') || v.new_verdict.includes('ACCUM')" [class.neg]="v.new_verdict.includes('SELL') || v.new_verdict.includes('REDUCE')">
                        {{ v.new_verdict }}
                      </span>
                    </span>
                    <span class="lr-meta">{{ v.price ? ('₹' + v.price) : '' }}</span>
                  </button>
                }
              </div>
            }
          </div>

          <div class="cc-card">
            <div class="sec-title">🔥 Latest Corporate Catalysts</div>
            @if (d.fresh_catalysts.length === 0) {
              <div class="empty-msg">No catalysts scanned yet. Run Catalyst Scan in Catalyst Radar.</div>
            } @else {
              <div class="list-rows">
                @for (c of d.fresh_catalysts; track c.symbol + c.title) {
                  <button type="button" class="list-row list-row--col" (click)="openStock(c.symbol)">
                    <div class="lr-top">
                      <span class="lr-sym">{{ c.symbol }}</span>
                      <span class="cat-badge">{{ c.tier || c.category }}</span>
                    </div>
                    <div class="lr-title">{{ c.title }}</div>
                  </button>
                }
              </div>
            }
          </div>
        </div>

        <!-- 4. Top Movers -->
        <div class="cc-two-col">
          <div class="cc-card">
            <div class="sec-title">🚀 Top Gainers (Latest Quotes)</div>
            <div class="list-rows">
              @for (m of d.top_gainers; track m.symbol) {
                <button type="button" class="list-row" (click)="openStock(m.symbol)">
                  <span class="lr-sym">{{ m.symbol }}</span>
                  <span class="lr-name">{{ m.name }}</span>
                  <span class="lr-px">₹{{ m.ltp | number:'1.1-2' }}</span>
                  <span class="lr-pct pos">+{{ m.change_pct | number:'1.2-2' }}%</span>
                </button>
              }
            </div>
          </div>

          <div class="cc-card">
            <div class="sec-title">🔻 Top Losers (Latest Quotes)</div>
            <div class="list-rows">
              @for (m of d.top_losers; track m.symbol) {
                <button type="button" class="list-row" (click)="openStock(m.symbol)">
                  <span class="lr-sym">{{ m.symbol }}</span>
                  <span class="lr-name">{{ m.name }}</span>
                  <span class="lr-px">₹{{ m.ltp | number:'1.1-2' }}</span>
                  <span class="lr-pct neg">{{ m.change_pct | number:'1.2-2' }}%</span>
                </button>
              }
            </div>
          </div>
        </div>
      }
    </div>
  `,
  styles: [`
    .cc-wrap { padding: 12px; width: 100%; max-width: 100%; margin: 0; box-sizing: border-box; }
    .cc-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
    .cc-title { margin: 0; font-size: 1.25rem; font-weight: 800; color: #f8fafc; }
    .cc-sub { font-size: 0.8rem; color: #94a3b8; margin-top: 2px; }
    .cc-refresh-btn {
      background: rgba(56, 189, 248, 0.16); border: 1px solid rgba(56, 189, 248, 0.45);
      color: #e0f2fe; padding: 7px 14px; border-radius: 9px; font-weight: 700; font-size: 0.8rem; cursor: pointer;
    }
    .cc-refresh-btn:hover:not(:disabled) { background: rgba(56, 189, 248, 0.28); }
    .cc-error { padding: 12px 16px; border-radius: 10px; background: rgba(244, 63, 94, 0.14); border: 1px solid #f43f5e; color: #fda4af; }
    .health-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 16px; }
    .h-card { background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 12px; padding: 12px 14px; }
    .h-card.h-warn { border-color: #f59e0b; background: rgba(245, 158, 11, 0.08); }
    .h-label { font-size: 0.74rem; color: #94a3b8; font-weight: 600; }
    .h-val { font-size: 1.15rem; font-weight: 800; color: #f8fafc; font-family: 'JetBrains Mono', monospace; margin: 3px 0; }
    .h-sub { font-size: 0.7rem; color: #64748b; }
    .cc-section, .cc-card { background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 12px; padding: 14px 16px; margin-bottom: 16px; }
    .sec-title { font-size: 0.88rem; font-weight: 700; color: #7dd3fc; margin-bottom: 10px; }
    .pulse-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
    .pulse-card { background: rgba(30, 41, 59, 0.65); border: 1px solid rgba(148, 163, 184, 0.16); border-radius: 10px; padding: 10px 12px; }
    .p-name { font-size: 0.8rem; font-weight: 700; color: #e2e8f0; }
    .p-tkr { font-size: 0.68rem; color: #94a3b8; font-family: 'JetBrains Mono', monospace; }
    .p-lvl { font-size: 1.15rem; font-weight: 800; color: #f8fafc; font-family: 'JetBrains Mono', monospace; margin: 2px 0; }
    .p-chg { font-size: 0.78rem; font-weight: 700; font-family: 'JetBrains Mono', monospace; }
    .p-dt { font-size: 0.68rem; color: #94a3b8; font-weight: 400; }
    .sec-head-row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
    .sec-head-row .sec-title { margin-bottom: 0; }
    .sec-breadth { display: inline-flex; gap: 6px; align-items: center; }
    .sb-pill { font-size: 0.7rem; font-weight: 700; padding: 2px 8px; border-radius: 999px; }
    .sb-up { background: rgba(16, 185, 129, 0.16); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.35); }
    .sb-dn { background: rgba(239, 68, 68, 0.16); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.35); }
    .sector-idx-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(195px, 1fr)); gap: 8px; }
    .sec-idx-card {
      background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(148, 163, 184, 0.18);
      border-left: 3px solid #64748b; border-radius: 9px; padding: 9px 11px;
      display: flex; flex-direction: column; gap: 4px;
    }
    .sec-idx-card.sec-pos { border-left-color: #10b981; background: rgba(16, 185, 129, 0.06); }
    .sec-idx-card.sec-neg { border-left-color: #ef4444; background: rgba(239, 68, 68, 0.06); }
    .sec-idx-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
    .sec-idx-name { font-size: 0.76rem; font-weight: 700; color: #f1f5f9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .sec-idx-chg { font-family: 'JetBrains Mono', monospace; font-size: 0.76rem; font-weight: 800; white-space: nowrap; }
    .sec-idx-bot { display: flex; justify-content: space-between; align-items: center; font-size: 0.69rem; color: #94a3b8; font-family: 'JetBrains Mono', monospace; }
    .sec-idx-dt { color: #64748b; font-size: 0.65rem; }
    :host-context([data-theme='light']) .sec-idx-card { background: #ffffff; border-color: #e2e8f0; }
    :host-context([data-theme='light']) .sec-idx-card.sec-pos { background: #f0fdf4; border-left-color: #059669; }
    :host-context([data-theme='light']) .sec-idx-card.sec-neg { background: #fef2f2; border-left-color: #dc2626; }
    :host-context([data-theme='light']) .sec-idx-name { color: #0f172a; }
    .cc-two-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; }
    .list-rows { display: flex; flex-direction: column; gap: 6px; }
    .list-row {
      display: flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%; text-align: left;
      background: rgba(30, 41, 59, 0.55); border: 1px solid rgba(148, 163, 184, 0.14); border-radius: 8px;
      padding: 8px 10px; cursor: pointer; color: #e2e8f0; font-size: 0.78rem;
    }
    .list-row:hover { border-color: rgba(56, 189, 248, 0.5); background: rgba(56, 189, 248, 0.1); }
    .list-row--col { flex-direction: column; align-items: flex-start; gap: 4px; }
    .lr-top { display: flex; justify-content: space-between; width: 100%; align-items: center; }
    .lr-sym { font-family: 'JetBrains Mono', monospace; font-weight: 800; color: #38bdf8; min-width: 90px; }
    .lr-name { flex: 1; color: #94a3b8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .lr-title { font-size: 0.76rem; color: #cbd5e1; line-height: 1.3; }
    .lr-delta { font-family: 'JetBrains Mono', monospace; font-weight: 700; }
    .v-old { color: #94a3b8; }
    .lr-px, .lr-pct, .lr-meta { font-family: 'JetBrains Mono', monospace; font-weight: 700; }
    .cat-badge { font-size: 0.66rem; padding: 1px 7px; border-radius: 999px; background: rgba(245, 158, 11, 0.18); color: #fbbf24; font-weight: 700; }
    .empty-msg { font-size: 0.78rem; color: #64748b; padding: 8px 0; }
    .pos { color: #34d399 !important; }
    .neg { color: #fb7185 !important; }
    :host-context([data-theme='light']) .cc-title,
    :host-context([data-theme='light']) .h-val,
    :host-context([data-theme='light']) .p-lvl,
    :host-context([data-theme='light']) .p-name { color: #0f172a; }
    :host-context([data-theme='light']) .h-card,
    :host-context([data-theme='light']) .cc-section,
    :host-context([data-theme='light']) .cc-card { background: #ffffff; border-color: #cbd5e1; }
    :host-context([data-theme='light']) .pulse-card,
    :host-context([data-theme='light']) .list-row { background: #f8fafc; border-color: #e2e8f0; color: #0f172a; }
    :host-context([data-theme='light']) .lr-title { color: #334155; }
  `],
})
export class CommandCenterComponent implements OnInit {
  loading = signal(false);
  error = signal<string | null>(null);
  data = signal<CommandCenterResponse | null>(null);

  ngOnInit(): void {
    void this.load();
  }

  async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const resp = await fetch('/api/command-center');
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      this.data.set((await resp.json()) as CommandCenterResponse);
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to load Command Center');
    } finally {
      this.loading.set(false);
    }
  }

  openStock(symbol: string): void {
    stocksStore.selectSymbol(symbol);
  }

  shortTs(ts: string | null): string {
    if (!ts) return 'Never';
    return String(ts).replace('T', ' ').slice(0, 16);
  }
}
