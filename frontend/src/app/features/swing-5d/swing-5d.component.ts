/**
 * 5-Day Top 5 Momentum Breakout View.
 * Two-stage funnel:
 *   Stage 1: Strict quantitative 5-session breakout screen (liquidity, ATR% 2.2-6.5%, contraction, RVOL, Stage-2)
 *   Stage 2: Deep research verification gate (earnings guardrail, news sentiment, fundamental health)
 *
 * Strictly Read-Only Advisory — no order placement or investment advice.
 */

import { Component, OnInit, TemplateRef, ViewChild, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ApiService, Swing5dPick, Swing5dResponse } from '../../core/services/api.service';
import { stocksStore } from '../../core/stores/stocks.store';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { TriggerAlertsBannerComponent } from '../dashboard/trigger-alerts-banner.component';
import { PreBreakoutRadarComponent } from '../dashboard/pre-breakout-radar.component';
import { QuickPicksTableComponent } from '../dashboard/quick-picks-table.component';

@Component({
  selector: 'app-swing-5d',
  standalone: true,
  imports: [
    CommonModule,
    StoxGridComponent,
    TriggerAlertsBannerComponent,
    PreBreakoutRadarComponent,
    QuickPicksTableComponent,
  ],
  template: `
    <div class="swing5d-wrap">
      <!-- Automated Trigger-Crossed Alerts -->
      <app-trigger-alerts-banner></app-trigger-alerts-banner>

      <!-- Today's Quick Picks -->
      <app-quick-picks-table></app-quick-picks-table>

      <!-- Pre-Breakout Bullish Radar (4-Week Projections) -->
      <app-pre-breakout-radar></app-pre-breakout-radar>

      <!-- 5-Session Momentum Top 5 -->
      <div class="stox-banner-wrap">
        <div class="stox-banner-card stox-banner-card--emerald">
          <div class="stox-banner-header">
            <div class="stox-banner-title-block">
              <div class="stox-banner-heading">
                ⚡ 5-Session Momentum Top 5 (10%–15% Target Swing)
              </div>
              <div class="stox-banner-sub">
                Stage-1 Quantitative Breakout + Stage-2 Deep Research Verification
                @if (data(); as d) {
                  <span> · As of {{ d.as_of_date || 'Latest' }} · Scanned {{ d.scanned_count }} stocks ({{ d.qualified_count }} qualified)</span>
                }
              </div>
            </div>

            <div class="stox-banner-controls">
              <select
                class="universe-select"
                [value]="universe()"
                (change)="onUniverseChange($event)"
                title="Select stock universe"
              >
                <option value="midcap250">Midcap 250 + Curated</option>
                <option value="largecap">Large Cap (Nifty 100)</option>
                <option value="curated">Curated Watchlist</option>
              </select>

              <button
                type="button"
                class="stox-banner-toggle"
                (click)="toggleBacktest()"
                [disabled]="loading()"
              >
                {{ showBacktest() ? 'Hide Backtest' : '📊 Run 180D Backtest' }}
              </button>

              <button
                type="button"
                class="stox-banner-toggle"
                (click)="loadData()"
                [disabled]="loading()"
              >
                {{ loading() ? 'Scanning…' : '↻ Refresh' }}
              </button>
            </div>
          </div>

          <div class="stox-banner-body">
            <!-- Market Regime & Breadth Strip -->
            @if (data(); as d) {
              <div class="regime-strip">
                <span class="regime-pill" [ngClass]="regimeClass(d.market_regime)">
                  Market Regime: <strong>{{ d.market_regime }}</strong> ({{ d.breadth_pct | number:'1.1-1' }}% above 20-EMA)
                </span>
                <span class="stox-banner-tip stox-banner-tip--emerald">
                  ⚠️ Research &amp; Educational Only. Walk-forward selectivity + asymmetric R:R (10–15% target vs 4–6% stop) drives expectancy; no strategy guarantees 90% wins.
                </span>
              </div>
            }

            <!-- Optional Walk-Forward Backtest Summary -->
            @if (showBacktest() && data()?.backtest; as bt) {
              <div class="bt-panel">
                <div class="bt-header">
                  <strong>📈 Lookahead-Free Walk-Forward Backtest ({{ bt.lookback_days }}D · Min Score {{ bt.min_score }})</strong>
                  <span class="bt-range">
                    @if (bt.eval_date_range) {
                      {{ bt.eval_date_range[0] }} → {{ bt.eval_date_range[1] }}
                    }
                    · Skipped {{ bt.skipped_bearish_days || 0 }} bearish-breadth days
                  </span>
                </div>
                <div class="bt-metrics">
                  <div class="bt-stat">
                    <span class="bt-lbl">Total Trades</span>
                    <strong class="bt-val">{{ bt.total_trades }}</strong>
                  </div>
                  <div class="bt-stat">
                    <span class="bt-lbl">Target Hit (10–15%)</span>
                    <strong class="bt-val accent-green">{{ bt.target_hit_rate_pct | number:'1.1-1' }}% ({{ bt.hit_target }})</strong>
                  </div>
                  <div class="bt-stat">
                    <span class="bt-lbl">Positive Close Rate</span>
                    <strong class="bt-val accent-sky">{{ bt.positive_trade_rate_pct | number:'1.1-1' }}%</strong>
                  </div>
                  <div class="bt-stat">
                    <span class="bt-lbl">Stop Hit</span>
                    <strong class="bt-val accent-red">{{ bt.hit_stop }} (Avg {{ bt.avg_loss_pct | number:'1.2-2' }}%)</strong>
                  </div>
                  <div class="bt-stat">
                    <span class="bt-lbl">Profit Factor</span>
                    <strong class="bt-val accent-green">{{ bt.profit_factor | number:'1.2-2' }}</strong>
                  </div>
                  <div class="bt-stat">
                    <span class="bt-lbl">Expectancy / Trade</span>
                    <strong class="bt-val" [class.accent-green]="bt.expectancy_pct > 0" [class.accent-red]="bt.expectancy_pct <= 0">
                      {{ bt.expectancy_pct >= 0 ? '+' : '' }}{{ bt.expectancy_pct | number:'1.2-2' }}%
                    </strong>
                  </div>
                </div>
              </div>
            }
          </div>
        </div>
      </div>

      <!-- Error / Loading -->
      @if (error()) {
        <div class="error-box">{{ error() }}</div>
      }

      @if (loading()) {
        <div class="loading-box">Running Stage-1 quantitative screen &amp; Stage-2 deep research verification…</div>
      } @else {
        @if (picks().length > 0) {
          <div class="stox-filter-bar">
            <div class="stox-filter-pills" role="group" aria-label="Swing 5D verdict filter">
              <button type="button" class="stox-filter-pill" [class.active]="verdictFilter() === 'ALL'" (click)="verdictFilter.set('ALL')">All ({{ picks().length }})</button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="verdictFilter() === 'BUY'" (click)="verdictFilter.set('BUY')">BUY (5D Swing)</button>
              <button type="button" class="stox-filter-pill pill-hold" [class.active]="verdictFilter() === 'WATCHLIST'" (click)="verdictFilter.set('WATCHLIST')">Watchlist</button>
            </div>
            <div class="stox-filter-pills" role="group" aria-label="Volume and R:R toggles">
              <button type="button" class="stox-filter-pill" [class.active]="highVolOnly()" (click)="highVolOnly.set(!highVolOnly())">Vol ≥ 1.5x</button>
              <button type="button" class="stox-filter-pill" [class.active]="minRr2Only()" (click)="minRr2Only.set(!minRr2Only())">R:R ≥ 2x</button>
            </div>
            <div class="stox-filter-search-wrap">
              <input
                type="text"
                class="stox-filter-search"
                [value]="searchQuery()"
                (input)="onSearchInput($event)"
                placeholder="Search symbol or sector…"
                aria-label="Search 5-day swing picks"
              />
              @if (searchQuery()) {
                <button type="button" class="stox-filter-clear" (click)="searchQuery.set('')" aria-label="Clear search">✕</button>
              }
            </div>
            @if (verdictFilter() !== 'ALL' || highVolOnly() || minRr2Only() || searchQuery()) {
              <button type="button" class="stox-filter-reset" (click)="resetFilters()">Reset</button>
            }
          </div>
        }
        <app-stox-grid
          [data]="filteredPicks()"
          [columns]="columns"
          [clickable]="true"
          [rowSymbolFn]="rowSymbolFn"
          [rowClass]="rowClassFn"
          [emptyText]="'No stocks match your filters or passed both Stage-1 breakout and Stage-2 deep research gates today.'"
          (rowClick)="onRowClick($event)"
        ></app-stox-grid>
      }

      <!-- Templates MUST stay outside @if blocks so @ViewChild(..., { static: true }) resolves -->
      <ng-template #symTpl let-row>
        <div class="sym-cell">
          <span class="sym-pill sym-pill--green">{{ row.symbol }}</span>
          <div class="sym-sub">{{ row.name || row.symbol }}</div>
        </div>
      </ng-template>

      <ng-template #verdictTpl let-row>
        <span
          class="verdict-badge"
          [class.verdict-buy]="row.verdict === 'BUY (5D SWING)'"
          [class.verdict-watch]="row.verdict === 'WATCHLIST'"
        >
          {{ row.verdict }}
        </span>
      </ng-template>

      <ng-template #scoreTpl let-row>
        <div class="score-cell">
          <span class="score-pill" [class.high-score]="row.deep_research_score >= 85">
            {{ row.deep_research_score }}/100
          </span>
          <span class="col-muted">S1: {{ row.setup_score }}</span>
        </div>
      </ng-template>

      <ng-template #mlTpl let-row>
        <span class="ml-prob-pill" *ngIf="row.ml_win_prob != null; else noMlS5" [class.ml-high]="row.ml_win_prob >= 65" [class.ml-mod]="row.ml_win_prob >= 55 && row.ml_win_prob < 65">{{ row.ml_win_prob | number:'1.0-0' }}%</span>
        <ng-template #noMlS5><span class="col-muted">—</span></ng-template>
      </ng-template>

      <ng-template #entryTpl let-row>
        <span class="entry-chip">₹{{ row.entry_price | number:'1.2-2' }}</span>
      </ng-template>

      <ng-template #targetTpl let-row>
        <div class="tp-cell">
          <span class="upside-pill">₹{{ row.target_price | number:'1.2-2' }} (+{{ row.upside_pct | number:'1.1-1' }}%)</span>
        </div>
      </ng-template>

      <ng-template #stopTpl let-row>
        <span class="sl-chip">₹{{ row.stop_loss | number:'1.2-2' }} (-{{ row.risk_pct | number:'1.1-1' }}%)</span>
      </ng-template>

      <ng-template #rrTpl let-row>
        <span class="rr-pill">1:{{ row.rr_ratio | number:'1.1-1' }}</span>
      </ng-template>

      <ng-template #metricsTpl let-row>
        <div class="micro-tags">
          <span class="micro-tag">ATR {{ row.atr_pct | number:'1.1-1' }}%</span>
          <span class="micro-tag" [class.micro-tag--good]="row.rvol >= 1.5">RVOL {{ row.rvol | number:'1.2-2' }}x</span>
          <span class="micro-tag">RSI {{ row.rsi_14 | number:'1.0-0' }}</span>
        </div>
      </ng-template>

      <ng-template #researchTpl let-row>
        <div class="col-proj">
          <div class="proj-line">{{ row.research_summary }}</div>
        </div>
      </ng-template>
    </div>
  `,
  styles: [`
    .swing5d-wrap {
      padding: 10px 12px 16px 12px;
      margin: 0;
      width: 100%;
      box-sizing: border-box;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .universe-select {
      background: rgba(15, 23, 42, 0.8);
      color: #e2e8f0;
      border: 1px solid rgba(148, 163, 184, 0.25);
      border-radius: 6px;
      padding: 5px 10px;
      font-size: 0.75rem;
    }
    .regime-strip {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 12px;
      margin-top: 8px;
    }
    .regime-pill {
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.74rem;
      border: 1px solid rgba(148, 163, 184, 0.25);
      background: rgba(15, 23, 42, 0.5);
    }
    .regime-bullish {
      color: #34d399;
      border-color: rgba(16, 185, 129, 0.4);
      background: rgba(16, 185, 129, 0.12);
    }
    .regime-neutral {
      color: #fbbf24;
      border-color: rgba(245, 158, 11, 0.4);
      background: rgba(245, 158, 11, 0.12);
    }
    .regime-bearish {
      color: #f87171;
      border-color: rgba(239, 68, 68, 0.4);
      background: rgba(239, 68, 68, 0.12);
    }
    .bt-panel {
      margin-top: 12px;
      padding: 12px;
      border-radius: 8px;
      border: 1px solid rgba(56, 189, 248, 0.25);
      background: rgba(15, 23, 42, 0.55);
    }
    .bt-header {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 8px;
      font-size: 0.78rem;
      margin-bottom: 10px;
    }
    .bt-range { color: #94a3b8; font-size: 0.72rem; }
    .bt-metrics {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 10px;
    }
    .bt-stat {
      display: flex;
      flex-direction: column;
      gap: 2px;
      padding: 8px 10px;
      border-radius: 6px;
      background: rgba(255, 255, 255, 0.03);
    }
    .bt-lbl { font-size: 0.68rem; color: #94a3b8; text-transform: uppercase; }
    .bt-val { font-size: 0.88rem; }
    .sym-cell { display: flex; flex-direction: column; gap: 2px; }
    .sym-sub { font-size: 0.68rem; color: #94a3b8; max-width: 140px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .score-cell { display: flex; align-items: center; gap: 6px; }
    .verdict-buy { background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.4); }
    .verdict-watch { background: rgba(245, 158, 11, 0.16); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.4); }
    .loading-box, .error-box {
      padding: 20px;
      border-radius: 10px;
      text-align: center;
      font-size: 0.85rem;
      background: rgba(15, 23, 42, 0.55);
      border: 1px solid rgba(148, 163, 184, 0.2);
    }
    .error-box { color: #f87171; border-color: rgba(239, 68, 68, 0.35); }
  `]
})
export class Swing5dComponent implements OnInit {
  @ViewChild('symTpl', { static: true }) symTpl!: TemplateRef<any>;
  @ViewChild('verdictTpl', { static: true }) verdictTpl!: TemplateRef<any>;
  @ViewChild('scoreTpl', { static: true }) scoreTpl!: TemplateRef<any>;
  @ViewChild('mlTpl', { static: true }) mlTpl!: TemplateRef<any>;
  @ViewChild('entryTpl', { static: true }) entryTpl!: TemplateRef<any>;
  @ViewChild('targetTpl', { static: true }) targetTpl!: TemplateRef<any>;
  @ViewChild('stopTpl', { static: true }) stopTpl!: TemplateRef<any>;
  @ViewChild('rrTpl', { static: true }) rrTpl!: TemplateRef<any>;
  @ViewChild('metricsTpl', { static: true }) metricsTpl!: TemplateRef<any>;
  @ViewChild('researchTpl', { static: true }) researchTpl!: TemplateRef<any>;

  universe = signal<'midcap250' | 'curated' | 'largecap'>('midcap250');
  showBacktest = signal<boolean>(false);
  loading = signal<boolean>(false);
  error = signal<string | null>(null);
  data = signal<Swing5dResponse | null>(null);
  picks = computed<Swing5dPick[]>(() => this.data()?.picks ?? []);
  verdictFilter = signal<'ALL' | 'BUY' | 'WATCHLIST'>('ALL');
  highVolOnly = signal<boolean>(false);
  minRr2Only = signal<boolean>(false);
  searchQuery = signal<string>('');

  filteredPicks = computed<Swing5dPick[]>(() => {
    const rows = this.picks();
    const vf = this.verdictFilter();
    const hv = this.highVolOnly();
    const rr2 = this.minRr2Only();
    const q = this.searchQuery().trim().toLowerCase();
    return rows.filter(p => {
      if (vf === 'BUY' && p.verdict !== 'BUY (5D SWING)') return false;
      if (vf === 'WATCHLIST' && p.verdict !== 'WATCHLIST') return false;
      if (hv && (p.rvol ?? 0) < 1.5) return false;
      if (rr2 && (p.rr_ratio ?? 0) < 2.0) return false;
      if (q) {
        const hay = `${p.symbol} ${p.name || ''} ${p.sector || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  });

  columns: StoxGridColumn<Swing5dPick>[] = [];
  rowSymbolFn = (row: Swing5dPick) => row.symbol;
  rowClassFn = (row: Swing5dPick) => (row.verdict === 'BUY (5D SWING)' ? 'row-bullish' : '');

  ngOnInit(): void {
    this.columns = [
      { id: 'symbol', header: 'Stock', accessorFn: r => r.symbol, cellTemplate: this.symTpl, sortable: true },
      { id: 'verdict', header: 'Verdict', accessorFn: r => r.verdict, cellTemplate: this.verdictTpl, sortable: true },
      { id: 'score', header: 'Conviction', accessorFn: r => r.deep_research_score, cellTemplate: this.scoreTpl, sortable: true },
      { id: 'ml_win_prob', header: 'ML Prob %', accessorFn: r => (r as any).ml_win_prob ?? -1, cellTemplate: this.mlTpl, sortable: true, align: 'center' },
      { id: 'entry', header: 'Entry', accessorFn: r => r.entry_price, cellTemplate: this.entryTpl, sortable: true, align: 'right' },
      { id: 'target', header: '5D Target', accessorFn: r => r.upside_pct, cellTemplate: this.targetTpl, sortable: true, align: 'right' },
      { id: 'stop', header: 'Stop Loss', accessorFn: r => r.risk_pct, cellTemplate: this.stopTpl, sortable: true, align: 'right' },
      { id: 'rr', header: 'R:R', accessorFn: r => r.rr_ratio, cellTemplate: this.rrTpl, sortable: true, align: 'center' },
      { id: 'metrics', header: 'Volatility & Flow', accessorFn: r => r.rvol, cellTemplate: this.metricsTpl, sortable: true },
      { id: 'research', header: 'Deep Research Gate', accessorFn: r => r.research_summary, cellTemplate: this.researchTpl, sortable: false },
    ];
    this.loadData();
  }

  async loadData(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const res = await ApiService.getSwing5d(this.universe(), this.showBacktest());
      this.data.set(res);
    } catch (err: any) {
      this.error.set(err?.message || 'Failed to load 5-Day Top 5 setups');
    } finally {
      this.loading.set(false);
    }
  }

  onUniverseChange(event: Event): void {
    const val = (event.target as HTMLSelectElement).value;
    this.universe.set(val === 'curated' ? 'curated' : (val === 'largecap' ? 'largecap' : 'midcap250'));
    this.loadData();
  }

  onSearchInput(event: Event): void {
    this.searchQuery.set((event.target as HTMLInputElement).value);
  }

  resetFilters(): void {
    this.verdictFilter.set('ALL');
    this.highVolOnly.set(false);
    this.minRr2Only.set(false);
    this.searchQuery.set('');
  }

  toggleBacktest(): void {
    this.showBacktest.set(!this.showBacktest());
    this.loadData();
  }

  regimeClass(regime: string): string {
    if (regime === 'BULLISH') return 'regime-bullish';
    if (regime === 'BEARISH') return 'regime-bearish';
    return 'regime-neutral';
  }

  onRowClick(row: Swing5dPick): void {
    if (row.symbol) {
      stocksStore.selectSymbol(row.symbol);
    }
  }
}
