import { Component, OnInit, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../../core/services/api.service';
import { stocksStore } from '../../core/stores/stocks.store';
import { formatDate } from '../../core/utils/date';
import {
  StoxBadgeComponent,
  StoxBannerComponent,
  StoxMetricChipComponent,
  StoxStatusBoxComponent,
  StoxSymbolPillComponent,
  StoxTone,
} from '../../shared/ui';

interface HistoryEntry {
  as_of_date: string;
  price: number | null;
  verdict: string | null;
  confidence_pct: number | null;
  long_term_verdict: string | null;
  chart_pattern: string | null;
  setup_stage: string | null;
  breakout_trigger: number | null;
  target: number | null;
  stop: number | null;
  upside_pct: number | null;
  projection_summary: string | null;
  day_change_pct: number | null;
  next_day_pct: number | null;
  return_since_pct: number | null;
  sessions_since: number;
  outcome: string;
  outcome_date: string | null;
  result: 'green' | 'red' | 'neutral' | 'pending';
}

interface HistoryStock {
  symbol: string;
  name: string;
  sector: string;
  tags: string[];
  latest_close: number | null;
  entries: HistoryEntry[];
}

interface HistorySummary {
  calls: number;
  green: number;
  red: number;
  neutral: number;
  pending: number;
}

type HistoryCategory = 'all' | 'pre_breakout' | 'buy' | 'fundamental';
type ResultFilter = 'all' | 'green' | 'red' | 'pending';

@Component({
  selector: 'app-signal-history',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    StoxBannerComponent,
    StoxBadgeComponent,
    StoxMetricChipComponent,
    StoxStatusBoxComponent,
    StoxSymbolPillComponent,
  ],
  template: `
    <div class="sh-page">
      <stox-banner
        heading="🗓️ Signal History & Audit Trail"
        subtitle="Session-by-session system verdicts scored against subsequent price action, targets, and stop losses."
      >
        <div actions class="sh-actions">
          <button type="button" class="sh-btn" (click)="load()" [disabled]="loading() || !activeSymbol()">
            {{ loading() ? '↻ Loading…' : '↻ Refresh' }}
          </button>
        </div>

        <div meta class="sh-toolbar">
          <div class="sh-stock-picker">
            <input
              class="sh-input sh-sym-input"
              type="text"
              list="sh-symbol-list"
              placeholder="Search stock (e.g. RELIANCE, TCS)…"
              [ngModel]="symbolInput()"
              (ngModelChange)="onSymbolInput($event)"
              (keydown.enter)="loadSelectedSymbol()"
            />
            <datalist id="sh-symbol-list">
              @for (st of availableStocks(); track st.symbol) {
                <option [value]="st.symbol">{{ st.symbol }} — {{ st.name }}</option>
              }
            </datalist>
            <button
              type="button"
              class="sh-btn sh-btn-primary"
              (click)="loadSelectedSymbol()"
              [disabled]="loading() || !symbolInput().trim()"
            >
              Load Stock
            </button>
          </div>

          <div class="sh-chips">
            @for (c of categories; track c.value) {
              <button
                type="button"
                class="sh-chip"
                [class.active]="category() === c.value"
                (click)="setCategory(c.value)"
              >
                {{ c.label }}
              </button>
            }
          </div>

          <div class="sh-selects">
            <select class="sh-select" [ngModel]="days()" (ngModelChange)="setDays($event)" aria-label="History window">
              <option [ngValue]="30">Last 30 days</option>
              <option [ngValue]="60">Last 60 days</option>
              <option [ngValue]="90">Last 90 days</option>
              <option [ngValue]="180">Last 180 days</option>
            </select>
            <select class="sh-select" [ngModel]="selectedDate()" (ngModelChange)="selectedDate.set($event)" aria-label="Filter by date">
              <option value="">All dates (timeline)</option>
              @for (d of dates(); track d) {
                <option [value]="d">As of {{ fmt(d) }}</option>
              }
            </select>
          </div>
        </div>
      </stox-banner>

      @if (activeStock(); as st) {
        <div class="sh-kpi-grid">
          <div class="sh-kpi-card">
            <div class="sh-kpi-top">
              <stox-symbol-pill [symbol]="st.symbol" [showArrow]="true" (pillClick)="openStock(st.symbol)"></stox-symbol-pill>
              @if (st.latest_close) {
                <span class="sh-ltp">₹{{ st.latest_close | number:'1.2-2' }}</span>
              }
            </div>
            <div class="sh-stock-name" [title]="st.name">{{ st.name }}</div>
            <div class="sh-stock-meta">
              <span>{{ st.sector }}</span>
              @for (t of st.tags.slice(0, 3); track t) {
                <stox-badge tone="neutral" size="sm">{{ t }}</stox-badge>
              }
            </div>
          </div>

          <div class="sh-kpi-card">
            <div class="sh-kpi-label">Hit Rate (Decided)</div>
            <div class="sh-kpi-val" [class.val-good]="hitRateNum() >= 55" [class.val-bad]="hitRateNum() > 0 && hitRateNum() < 45">
              {{ hitRate() }}
            </div>
            <div class="sh-kpi-sub">{{ summary().green + summary().red }} decided of {{ summary().calls }} calls</div>
          </div>

          <div class="sh-kpi-card sh-kpi-good">
            <div class="sh-kpi-label">Green (Right)</div>
            <div class="sh-kpi-val val-good">{{ summary().green }}</div>
            <div class="sh-kpi-sub">Target hit or moved with call</div>
          </div>

          <div class="sh-kpi-card sh-kpi-bad">
            <div class="sh-kpi-label">Red (Wrong)</div>
            <div class="sh-kpi-val val-bad">{{ summary().red }}</div>
            <div class="sh-kpi-sub">Stop hit or moved against call</div>
          </div>

          <div class="sh-kpi-card">
            <div class="sh-kpi-label">Pending / Neutral</div>
            <div class="sh-kpi-val">{{ summary().pending }} <span class="sh-kpi-slash">/</span> {{ summary().neutral }}</div>
            <div class="sh-kpi-sub">Open or flat sessions</div>
          </div>
        </div>
      }

      @if (!activeSymbol()) {
        <stox-status-box tone="empty">
          Select a stock above to inspect its session-by-session signal timeline and outcome audit trail.
        </stox-status-box>
      } @else if (loading()) {
        <stox-status-box tone="loading">
          Loading signal timeline for {{ activeSymbol() }}…
        </stox-status-box>
      } @else if (error()) {
        <stox-status-box tone="error">{{ error() }}</stox-status-box>
      } @else if (timelineEntries().length === 0) {
        <stox-status-box tone="empty">
          No signal history recorded for <strong>{{ activeSymbol() }}</strong> with the current filters.
        </stox-status-box>
      } @else {
        <div class="sh-timeline-wrap">
          <div class="sh-timeline-bar">
            <span class="sh-timeline-title">Signal Timeline ({{ timelineEntries().length }} sessions)</span>
            <div class="sh-chips">
              <button type="button" class="sh-chip" [class.active]="resultFilter() === 'all'" (click)="resultFilter.set('all')">All</button>
              <button type="button" class="sh-chip" [class.active]="resultFilter() === 'green'" (click)="resultFilter.set('green')">Green ({{ summary().green }})</button>
              <button type="button" class="sh-chip" [class.active]="resultFilter() === 'red'" (click)="resultFilter.set('red')">Red ({{ summary().red }})</button>
              <button type="button" class="sh-chip" [class.active]="resultFilter() === 'pending'" (click)="resultFilter.set('pending')">Pending ({{ summary().pending }})</button>
            </div>
          </div>

          <div class="sh-timeline">
            @for (e of timelineEntries(); track e.as_of_date) {
              <div class="sh-tl-item" [ngClass]="'res-' + e.result">
                <div class="sh-tl-rail">
                  <span class="sh-tl-dot" [ngClass]="'dot-' + e.result"></span>
                </div>

                <div class="sh-tl-card">
                  <div class="sh-tl-top">
                    <div class="sh-tl-left">
                      <span class="sh-tl-date">{{ fmt(e.as_of_date) }}</span>
                      @if (e.sessions_since > 0) {
                        <span class="sh-tl-age">{{ e.sessions_since }}d ago</span>
                      }
                      <stox-badge [tone]="verdictTone(e.verdict)" size="sm">{{ e.verdict || '—' }}</stox-badge>
                      @if (e.confidence_pct != null) {
                        <stox-badge tone="neutral" size="sm" [mono]="true">{{ e.confidence_pct }}% conf</stox-badge>
                      }
                      @if (e.setup_stage) {
                        <stox-badge tone="info" size="sm">{{ e.setup_stage }}</stox-badge>
                      }
                      @if (e.chart_pattern) {
                        <stox-badge tone="neutral" size="sm">{{ e.chart_pattern }}</stox-badge>
                      }
                      @if (e.long_term_verdict) {
                        <stox-badge tone="purple" size="sm">LT: {{ e.long_term_verdict }}</stox-badge>
                      }
                    </div>

                    <div class="sh-tl-right">
                      @if (e.return_since_pct != null) {
                        <stox-metric-chip [tone]="e.return_since_pct > 0 ? 'success' : (e.return_since_pct < 0 ? 'danger' : 'neutral')">
                          {{ e.return_since_pct > 0 ? '+' : '' }}{{ e.return_since_pct }}%
                        </stox-metric-chip>
                      }
                      <stox-badge [tone]="resultTone(e.result)" size="sm" [pill]="true">
                        {{ outcomeLabel(e) }}
                      </stox-badge>
                      @if (e.outcome_date) {
                        <span class="sh-tl-age">{{ fmt(e.outcome_date) }}</span>
                      }
                    </div>
                  </div>

                  <div class="sh-tl-levels">
                    @if (e.price != null) {
                      <span class="sh-lv-item">Price <strong>₹{{ e.price | number:'1.2-2' }}</strong></span>
                    }
                    @if (e.day_change_pct != null) {
                      <span class="sh-lv-item">
                        Day <strong [class.val-good]="e.day_change_pct > 0" [class.val-bad]="e.day_change_pct < 0">{{ e.day_change_pct > 0 ? '+' : '' }}{{ e.day_change_pct }}%</strong>
                      </span>
                    }
                    @if (e.breakout_trigger) {
                      <stox-metric-chip tone="info">Trigger ₹{{ e.breakout_trigger | number:'1.2-2' }}</stox-metric-chip>
                    }
                    @if (e.target) {
                      <stox-metric-chip tone="success">Target ₹{{ e.target | number:'1.2-2' }}</stox-metric-chip>
                    }
                    @if (e.stop) {
                      <stox-metric-chip tone="danger">Stop ₹{{ e.stop | number:'1.2-2' }}</stox-metric-chip>
                    }
                  </div>

                  @if (e.projection_summary) {
                    <div class="sh-tl-note">{{ e.projection_summary }}</div>
                  }
                </div>
              </div>
            }
          </div>
        </div>
      }
    </div>
  `,
  styles: [`
    .sh-page {
      padding: 14px 20px 36px;
      max-width: 1240px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .sh-actions { display: inline-flex; gap: 8px; align-items: center; }
    .sh-toolbar {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: center;
      margin-top: 10px;
      padding-top: 10px;
      border-top: 1px solid var(--border-card, rgba(148, 163, 184, 0.14));
    }
    .sh-stock-picker { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .sh-sym-input { min-width: 220px; max-width: 260px; text-transform: uppercase; }
    .sh-input, .sh-select {
      background: var(--bg-input, rgba(15, 23, 42, 0.65));
      border: 1px solid var(--border-color, rgba(148, 163, 184, 0.2));
      color: var(--text-main, #e2e8f0);
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 0.78rem;
      outline: none;
    }
    .sh-chips { display: inline-flex; gap: 6px; flex-wrap: wrap; }
    .sh-selects { display: inline-flex; gap: 6px; margin-left: auto; flex-wrap: wrap; }
    .sh-chip, .sh-btn {
      background: var(--tone-neutral-bg, rgba(148, 163, 184, 0.08));
      border: 1px solid var(--tone-neutral-border, rgba(148, 163, 184, 0.18));
      color: var(--tone-neutral-fg, #aeb8c6);
      padding: 5px 11px;
      border-radius: 999px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
    }
    .sh-chip.active {
      background: var(--tone-info-bg, rgba(124, 185, 220, 0.09));
      border-color: var(--tone-info-border, rgba(124, 185, 220, 0.24));
      color: var(--tone-info-fg, #7cb9dc);
    }
    .sh-btn-primary {
      background: var(--tone-info-bg, rgba(124, 185, 220, 0.14));
      border-color: var(--tone-info-border, rgba(124, 185, 220, 0.3));
      color: var(--tone-info-fg, #7cb9dc);
      border-radius: 8px;
      padding: 6px 12px;
    }
    .sh-btn:disabled { opacity: 0.5; cursor: not-allowed; }

    .sh-kpi-grid {
      display: grid;
      grid-template-columns: 1.6fr repeat(4, minmax(140px, 1fr));
      gap: 12px;
    }
    @media (max-width: 960px) {
      .sh-kpi-grid { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
      .sh-selects { margin-left: 0; }
    }
    .sh-kpi-card {
      background: var(--bg-card, rgba(18, 26, 43, 0.75));
      border: 1px solid var(--border-card, rgba(148, 163, 184, 0.14));
      border-radius: 12px;
      padding: 12px 14px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .sh-kpi-good { border-left: 3px solid var(--tone-success-fg, #6ec4a7); }
    .sh-kpi-bad { border-left: 3px solid var(--tone-danger-fg, #d98a8c); }
    .sh-kpi-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .sh-ltp { font-family: 'JetBrains Mono', monospace; font-weight: 700; font-size: 0.88rem; color: var(--text-main, #e2e8f0); }
    .sh-stock-name { font-size: 0.8rem; font-weight: 600; color: var(--text-main, #e2e8f0); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .sh-stock-meta { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; font-size: 0.72rem; color: var(--text-muted, #8b9bb0); }
    .sh-kpi-label { font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--text-muted, #8b9bb0); font-weight: 600; }
    .sh-kpi-val { font-size: 1.4rem; font-weight: 700; font-family: 'JetBrains Mono', monospace; color: var(--text-main, #e2e8f0); line-height: 1.2; }
    .sh-kpi-slash { opacity: 0.45; font-weight: 400; }
    .sh-kpi-sub { font-size: 0.72rem; color: var(--text-muted, #8b9bb0); }
    .val-good { color: var(--tone-success-fg, #6ec4a7); }
    .val-bad { color: var(--tone-danger-fg, #d98a8c); }

    /* ---- Vertical Signal Timeline ---- */
    .sh-timeline-wrap {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .sh-timeline-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      padding: 0 2px;
    }
    .sh-timeline-title { font-size: 0.88rem; font-weight: 700; color: var(--text-main, #e2e8f0); }
    .sh-timeline {
      display: flex;
      flex-direction: column;
      gap: 10px;
      position: relative;
    }
    .sh-tl-item {
      display: grid;
      grid-template-columns: 20px 1fr;
      gap: 10px;
      align-items: stretch;
    }
    .sh-tl-rail {
      display: flex;
      flex-direction: column;
      align-items: center;
      position: relative;
    }
    .sh-tl-rail::before {
      content: '';
      position: absolute;
      top: 0;
      bottom: -10px;
      width: 2px;
      background: var(--border-card, rgba(148, 163, 184, 0.18));
    }
    .sh-tl-item:last-child .sh-tl-rail::before { bottom: 50%; }
    .sh-tl-dot {
      width: 10px;
      height: 10px;
      border-radius: 50%;
      margin-top: 14px;
      z-index: 1;
      background: var(--tone-neutral-fg, #aeb8c6);
      border: 2px solid var(--bg-dark, #090d16);
    }
    .dot-green { background: var(--tone-success-fg, #6ec4a7); }
    .dot-red { background: var(--tone-danger-fg, #d98a8c); }
    .dot-pending { background: var(--tone-warning-fg, #d9b574); }

    .sh-tl-card {
      background: var(--bg-card, rgba(18, 26, 43, 0.75));
      border: 1px solid var(--border-card, rgba(148, 163, 184, 0.14));
      border-radius: 10px;
      padding: 11px 14px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .res-green .sh-tl-card { border-left: 3px solid var(--tone-success-fg, #6ec4a7); }
    .res-red .sh-tl-card { border-left: 3px solid var(--tone-danger-fg, #d98a8c); }
    .res-pending .sh-tl-card { border-left: 3px solid var(--tone-warning-fg, #d9b574); }

    .sh-tl-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .sh-tl-left, .sh-tl-right {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
    }
    .sh-tl-date {
      font-family: 'JetBrains Mono', monospace;
      font-weight: 700;
      font-size: 0.82rem;
      color: var(--text-main, #e2e8f0);
    }
    .sh-tl-age {
      font-size: 0.72rem;
      color: var(--text-muted, #8b9bb0);
    }
    .sh-tl-levels {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      font-size: 0.76rem;
      color: var(--text-muted, #8b9bb0);
    }
    .sh-lv-item {
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.75rem;
    }
    .sh-lv-item strong { color: var(--text-main, #e2e8f0); margin-left: 3px; }
    .sh-tl-note {
      font-size: 0.78rem;
      color: var(--text-secondary, #b8c4d4);
      line-height: 1.45;
      padding-top: 6px;
      border-top: 1px solid var(--border-card, rgba(148, 163, 184, 0.1));
    }
  `],
})
export class SignalHistoryComponent implements OnInit {
  categories: Array<{ value: HistoryCategory; label: string }> = [
    { value: 'all', label: 'All Calls' },
    { value: 'pre_breakout', label: '🚀 Pre-Breakout' },
    { value: 'buy', label: '📈 Buy / Accumulate' },
    { value: 'fundamental', label: '🏛️ Fundamental' },
  ];

  category = signal<HistoryCategory>('all');
  resultFilter = signal<ResultFilter>('all');
  days = signal<number>(60);
  selectedDate = signal<string>('');
  symbolInput = signal<string>('');
  activeSymbol = signal<string>('');
  loading = signal<boolean>(false);
  error = signal<string>('');
  stocks = signal<HistoryStock[]>([]);
  dates = signal<string[]>([]);
  summary = signal<HistorySummary>({ calls: 0, green: 0, red: 0, neutral: 0, pending: 0 });

  availableStocks = computed(() =>
    [...stocksStore.stocks()].sort((a, b) => a.symbol.localeCompare(b.symbol)),
  );

  activeStock = computed<HistoryStock | null>(() => {
    const list = this.stocks();
    return list.length > 0 ? list[0] : null;
  });

  timelineEntries = computed<HistoryEntry[]>(() => {
    const st = this.activeStock();
    if (!st) return [];
    const date = this.selectedDate();
    const rf = this.resultFilter();
    return st.entries.filter(e => {
      if (date && e.as_of_date !== date) return false;
      if (rf !== 'all' && e.result !== rf) return false;
      return true;
    });
  });

  hitRateNum = computed(() => {
    const s = this.summary();
    const decided = s.green + s.red;
    return decided > 0 ? Math.round((s.green / decided) * 100) : 0;
  });

  hitRate = computed(() => {
    const s = this.summary();
    const decided = s.green + s.red;
    return decided > 0 ? `${Math.round((s.green / decided) * 100)}%` : 'N/A';
  });

  fmt = formatDate;

  verdictTone(v: string | null): StoxTone {
    const u = (v || '').toUpperCase();
    if (u.includes('BUY') || u.includes('ACCUMULATE')) return 'success';
    if (u.includes('SELL') || u.includes('AVOID')) return 'danger';
    if (u.includes('HOLD') || u.includes('WAIT')) return 'warning';
    return 'neutral';
  }

  resultTone(r: HistoryEntry['result']): StoxTone {
    if (r === 'green') return 'success';
    if (r === 'red') return 'danger';
    if (r === 'pending') return 'warning';
    return 'neutral';
  }

  outcomeLabel(e: HistoryEntry): string {
    if (e.outcome === 'HIT_TARGET') return '🎯 Target Hit';
    if (e.outcome === 'HIT_STOP') return '🛑 Stop Hit';
    if (e.result === 'green') return '✓ Right';
    if (e.result === 'red') return '✕ Wrong';
    if (e.result === 'pending') return 'Pending';
    return 'Neutral';
  }

  openStock(symbol: string): void {
    if (symbol) stocksStore.selectSymbol(symbol);
  }

  ngOnInit(): void {
    const preselected = stocksStore.selectedSymbol();
    if (preselected) {
      this.symbolInput.set(preselected);
      this.activeSymbol.set(preselected);
      void this.load();
    }
  }

  onSymbolInput(val: string): void {
    const clean = (val || '').trim().toUpperCase();
    this.symbolInput.set(clean);
    if (clean && this.availableStocks().some(s => s.symbol === clean)) {
      this.activeSymbol.set(clean);
      void this.load();
    }
  }

  loadSelectedSymbol(): void {
    const sym = this.symbolInput().trim().toUpperCase();
    if (!sym) return;
    this.activeSymbol.set(sym);
    void this.load();
  }

  setCategory(c: HistoryCategory): void {
    this.category.set(c);
    if (this.activeSymbol()) void this.load();
  }

  setDays(d: number): void {
    this.days.set(Number(d));
    if (this.activeSymbol()) void this.load();
  }

  async load(): Promise<void> {
    const sym = this.activeSymbol().trim().toUpperCase();
    if (!sym) return;
    this.loading.set(true);
    this.error.set('');
    try {
      const res = await ApiService.getSignalHistory(this.days(), this.category(), sym);
      this.stocks.set(res?.stocks ?? []);
      this.dates.set(res?.dates ?? []);
      this.summary.set(res?.summary ?? { calls: 0, green: 0, red: 0, neutral: 0, pending: 0 });
      if (this.selectedDate() && !(res?.dates ?? []).includes(this.selectedDate())) {
        this.selectedDate.set('');
      }
    } catch (e: any) {
      this.error.set(e?.message || 'Could not load signal history.');
    } finally {
      this.loading.set(false);
    }
  }
}
