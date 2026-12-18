import { Component, OnInit, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../../core/services/api.service';
import { stocksStore } from '../../core/stores/stocks.store';
import { formatDate } from '../../core/utils/date';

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

@Component({
  selector: 'app-signal-history',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="sh-page">
      <div class="sh-head">
        <div>
          <h2 class="sh-title">🗓️ Signal History</h2>
          <p class="sh-sub">
            What the system said about each stock on every session, scored against the price that followed.
            <span class="g">Green</span> = call was right (target hit or moved the called way),
            <span class="r">Red</span> = wrong (stop hit or moved against the call).
          </p>
        </div>
        <button type="button" class="sh-btn" (click)="load()" [disabled]="loading()">🔄 Refresh</button>
      </div>

      <div class="sh-toolbar">
        <div class="sh-stock-picker">
          <input
            class="sh-input sh-sym-input"
            type="text"
            list="sh-symbol-list"
            placeholder="🔎 Select stock (e.g. RELIANCE, TCS)..."
            [ngModel]="symbolInput()"
            (ngModelChange)="onSymbolInput($event)"
            (keydown.enter)="loadSelectedSymbol()"
          />
          <datalist id="sh-symbol-list">
            @for (st of availableStocks(); track st.symbol) {
              <option [value]="st.symbol">{{ st.symbol }} — {{ st.name }}</option>
            }
          </datalist>
          <button type="button" class="sh-btn sh-btn-primary" (click)="loadSelectedSymbol()" [disabled]="loading() || !symbolInput().trim()">
            Load Stock
          </button>
        </div>

        <div class="sh-chips">
          @for (c of categories; track c.value) {
            <button type="button" class="sh-chip" [class.active]="category() === c.value" (click)="setCategory(c.value)">
              {{ c.label }}
            </button>
          }
        </div>
        <select class="sh-select" [ngModel]="days()" (ngModelChange)="setDays($event)" aria-label="History window">
          <option [ngValue]="30">Last 30 days</option>
          <option [ngValue]="60">Last 60 days</option>
          <option [ngValue]="90">Last 90 days</option>
          <option [ngValue]="180">Last 180 days</option>
        </select>
        <select class="sh-select" [ngModel]="selectedDate()" (ngModelChange)="selectedDate.set($event)" aria-label="Compare on date">
          <option value="">All dates (timeline)</option>
          @for (d of dates(); track d) {
            <option [value]="d">As of {{ fmt(d) }}</option>
          }
        </select>
      </div>

      @if (activeSymbol()) {
        <div class="sh-summary">
          <span class="sh-pill acc">Stock <b>{{ activeSymbol() }}</b></span>
          <span class="sh-pill">Calls <b>{{ summary().calls }}</b></span>
          <span class="sh-pill g">Green <b>{{ summary().green }}</b></span>
          <span class="sh-pill r">Red <b>{{ summary().red }}</b></span>
          <span class="sh-pill">Neutral <b>{{ summary().neutral }}</b></span>
          <span class="sh-pill">Pending <b>{{ summary().pending }}</b></span>
          <span class="sh-pill acc">Hit rate <b>{{ hitRate() }}</b></span>
        </div>
      }

      @if (!activeSymbol()) {
        <div class="sh-empty">
          Select a stock above to load its signal history instantly (per-stock loading keeps this page fast).
        </div>
      } @else if (loading()) {
        <div class="sh-empty">Loading history for {{ activeSymbol() }}…</div>
      } @else if (error()) {
        <div class="sh-empty err">{{ error() }}</div>
      } @else if (visibleStocks().length === 0) {
        <div class="sh-empty">
          No history yet for <strong>{{ activeSymbol() }}</strong> with this filter. A snapshot is saved every time a stock is analysed.
        </div>
      } @else {
        <div class="sh-grid">
          @for (s of visibleStocks(); track s.symbol) {
            <div class="sh-tile">
              <div class="sh-tile-head">
                <span class="sym">{{ s.symbol }}</span>
                <span class="nm" [title]="s.name">{{ s.name }}</span>
                @if (s.latest_close) {
                  <span class="px">₹{{ s.latest_close | number:'1.2-2' }}</span>
                }
              </div>
              <div class="sh-tile-sub">
                {{ s.sector }}
                @for (t of s.tags; track t) { <span class="tg">{{ t }}</span> }
              </div>
              <div class="sh-rows">
                @for (e of s.shown; track e.as_of_date) {
                  <div class="sh-row" [ngClass]="'res-' + e.result">
                    <div class="sh-row-top">
                      <span class="dt">{{ fmt(e.as_of_date) }}</span>
                      <span class="vd">{{ e.verdict || '-' }}</span>
                      @if (e.confidence_pct != null) { <span class="cf">{{ e.confidence_pct }}%</span> }
                      <span class="since" [class.up]="(e.return_since_pct ?? 0) > 0" [class.dn]="(e.return_since_pct ?? 0) < 0">
                        {{ e.return_since_pct == null ? 'pending' : (e.return_since_pct > 0 ? '+' : '') + e.return_since_pct + '%' }}
                      </span>
                    </div>
                    <div class="sh-row-mid">
                      @if (e.setup_stage) { <span class="badge stage">{{ e.setup_stage }}</span> }
                      @if (e.chart_pattern) { <span class="badge">{{ e.chart_pattern }}</span> }
                      @if (e.long_term_verdict) { <span class="badge lt">LT: {{ e.long_term_verdict }}</span> }
                      @if (e.outcome === 'HIT_TARGET') { <span class="badge ok">🎯 Target hit {{ e.outcome_date ? fmt(e.outcome_date) : '' }}</span> }
                      @if (e.outcome === 'HIT_STOP') { <span class="badge bad">🛑 Stop hit {{ e.outcome_date ? fmt(e.outcome_date) : '' }}</span> }
                    </div>
                    <div class="sh-row-lv">
                      @if (e.price) { <span>@ ₹{{ e.price | number:'1.2-2' }}</span> }
                      @if (e.breakout_trigger) { <span>Trigger ₹{{ e.breakout_trigger | number:'1.2-2' }}</span> }
                      @if (e.target) { <span>Target ₹{{ e.target | number:'1.2-2' }}</span> }
                      @if (e.stop) { <span>Stop ₹{{ e.stop | number:'1.2-2' }}</span> }
                      @if (e.day_change_pct != null) {
                        <span [class.up]="e.day_change_pct > 0" [class.dn]="e.day_change_pct < 0">
                          Day {{ e.day_change_pct > 0 ? '+' : '' }}{{ e.day_change_pct }}%
                        </span>
                      }
                      @if (e.sessions_since > 0) { <span>{{ e.sessions_since }} sessions later</span> }
                    </div>
                    @if (e.projection_summary) {
                      <div class="sh-row-note">{{ e.projection_summary }}</div>
                    }
                  </div>
                }
              </div>
            </div>
          }
        </div>
      }
    </div>
  `,
  styles: [`
    .sh-page { padding: 14px 22px 40px; max-width: 1600px; margin: 0 auto; display: flex; flex-direction: column; gap: 12px; }
    .sh-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
    .sh-title { margin: 0; font-size: 1.2rem; color: #f1f5f9; }
    .sh-sub { margin: 4px 0 0; font-size: 0.8rem; color: #94a3b8; max-width: 900px; }
    .g { color: #34d399; font-weight: 700; }
    .r { color: #f87171; font-weight: 700; }
    .sh-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .sh-chips { display: inline-flex; gap: 6px; flex-wrap: wrap; }
    .sh-chip, .sh-btn {
      background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.15); color: #e2e8f0;
      padding: 5px 11px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; cursor: pointer;
    }
    .sh-chip.active { background: rgba(56,189,248,0.2); border-color: #38bdf8; color: #7dd3fc; }
    .sh-btn:disabled { opacity: 0.5; }
    .sh-select, .sh-input {
      background: rgba(15,23,42,0.75); border: 1px solid rgba(255,255,255,0.15); color: #e2e8f0;
      border-radius: 8px; padding: 6px 10px; font-size: 0.76rem; outline: none;
    }
    .sh-input { min-width: 220px; flex: 1; max-width: 340px; }
    .sh-stock-picker { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .sh-sym-input { min-width: 240px; max-width: 280px; text-transform: uppercase; }
    .sh-btn-primary {
      background: linear-gradient(135deg, #0284c7, #6366f1); border: none; color: #fff;
      border-radius: 8px; padding: 6px 12px;
    }
    .sh-summary { display: flex; gap: 8px; flex-wrap: wrap; }
    .sh-pill {
      background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.12); color: #cbd5e1;
      padding: 3px 10px; border-radius: 8px; font-size: 0.74rem;
    }
    .sh-pill.g { color: #34d399; border-color: rgba(52,211,153,0.4); }
    .sh-pill.r { color: #f87171; border-color: rgba(248,113,113,0.4); }
    .sh-pill.acc { color: #7dd3fc; border-color: rgba(56,189,248,0.4); }
    .sh-empty { padding: 36px; text-align: center; color: #64748b; font-size: 0.85rem; }
    .sh-empty.err { color: #f87171; }
    .sh-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }
    .sh-tile {
      background: rgba(18,26,43,0.75); border: 1px solid rgba(255,255,255,0.09); border-radius: 12px;
      padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; min-width: 0;
    }
    .sh-tile-head { display: flex; align-items: center; gap: 8px; }
    .sym { background: rgba(56,189,248,0.16); color: #7dd3fc; border-radius: 6px; padding: 1px 8px; font-weight: 800; font-size: 0.8rem; }
    .nm { color: #cbd5e1; font-size: 0.78rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }
    .px { font-family: 'JetBrains Mono', monospace; font-size: 0.76rem; color: #e2e8f0; }
    .sh-tile-sub { font-size: 0.68rem; color: #64748b; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    .tg { background: rgba(255,255,255,0.06); border-radius: 999px; padding: 0 6px; }
    .sh-rows { display: flex; flex-direction: column; gap: 6px; max-height: 300px; overflow-y: auto; padding-right: 2px; }
    .sh-row {
      border-left: 4px solid #475569; background: rgba(255,255,255,0.03); border-radius: 6px;
      padding: 6px 8px; display: flex; flex-direction: column; gap: 3px;
    }
    .sh-row.res-green { border-left-color: #10b981; background: rgba(16,185,129,0.08); }
    .sh-row.res-red { border-left-color: #ef4444; background: rgba(239,68,68,0.08); }
    .sh-row.res-neutral { border-left-color: #94a3b8; }
    .sh-row.res-pending { border-left-color: #f59e0b; }
    .sh-row-top { display: flex; gap: 8px; align-items: center; font-size: 0.76rem; }
    .dt { font-family: 'JetBrains Mono', monospace; color: #94a3b8; }
    .vd { font-weight: 800; color: #f1f5f9; }
    .cf { color: #94a3b8; font-size: 0.7rem; }
    .since { margin-left: auto; font-weight: 800; font-family: 'JetBrains Mono', monospace; color: #94a3b8; }
    .up { color: #34d399; }
    .dn { color: #f87171; }
    .sh-row-mid { display: flex; gap: 5px; flex-wrap: wrap; }
    .badge { background: rgba(255,255,255,0.07); border-radius: 999px; padding: 0 7px; font-size: 0.66rem; color: #cbd5e1; }
    .badge.stage { background: rgba(56,189,248,0.16); color: #7dd3fc; }
    .badge.lt { background: rgba(167,139,250,0.16); color: #c4b5fd; }
    .badge.ok { background: rgba(16,185,129,0.2); color: #6ee7b7; }
    .badge.bad { background: rgba(239,68,68,0.2); color: #fca5a5; }
    .sh-row-lv { display: flex; gap: 10px; flex-wrap: wrap; font-size: 0.68rem; color: #94a3b8; font-family: 'JetBrains Mono', monospace; }
    .sh-row-note { font-size: 0.68rem; color: #64748b; line-height: 1.35; }

    :host-context([data-theme='light']) .sh-title { color: #0f172a; }
    :host-context([data-theme='light']) .sh-sub { color: #475569; }
    :host-context([data-theme='light']) .sh-tile { background: #ffffff; border-color: #e2e8f0; }
    :host-context([data-theme='light']) .nm,
    :host-context([data-theme='light']) .vd,
    :host-context([data-theme='light']) .px { color: #0f172a; }
    :host-context([data-theme='light']) .sh-row { background: #f8fafc; }
    :host-context([data-theme='light']) .sh-row.res-green { background: #ecfdf5; }
    :host-context([data-theme='light']) .sh-row.res-red { background: #fef2f2; }
    :host-context([data-theme='light']) .sh-chip,
    :host-context([data-theme='light']) .sh-btn,
    :host-context([data-theme='light']) .sh-select,
    :host-context([data-theme='light']) .sh-input,
    :host-context([data-theme='light']) .sh-pill { background: #f1f5f9; border-color: #cbd5e1; color: #1e293b; }
    :host-context([data-theme='light']) .sh-chip.active { background: #e0f2fe; border-color: #0284c7; color: #0369a1; }
  `]
})
export class SignalHistoryComponent implements OnInit {
  categories: Array<{ value: HistoryCategory; label: string }> = [
    { value: 'all', label: 'All calls' },
    { value: 'pre_breakout', label: '🚀 Pre-Breakout' },
    { value: 'buy', label: '📈 Buy / Accumulate' },
    { value: 'fundamental', label: '🏛️ Long-term / Fundamental' },
  ];

  category = signal<HistoryCategory>('all');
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

  hitRate = computed(() => {
    const s = this.summary();
    const decided = s.green + s.red;
    return decided > 0 ? `${Math.round((s.green / decided) * 100)}%` : 'n/a';
  });

  visibleStocks = computed(() => {
    const date = this.selectedDate();
    const out: Array<HistoryStock & { shown: HistoryEntry[] }> = [];
    for (const s of this.stocks()) {
      const shown = date ? s.entries.filter(e => e.as_of_date === date) : s.entries;
      if (shown.length === 0) continue;
      out.push({ ...s, shown });
    }
    return out;
  });

  fmt = formatDate;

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
