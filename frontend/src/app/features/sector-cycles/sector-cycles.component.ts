/**
 * Sector Quality, Trend, 100-Year Cycle & Fibonacci Timing Tab.
 * Uses shared <app-stox-grid> for the main tabular ranking and a rich
 * detail panel for Fibonacci price/time windows and top constituent stocks.
 */

import {
  Component,
  OnInit,
  ViewChild,
  TemplateRef,
  signal,
  computed,
  ChangeDetectionStrategy,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { stocksStore } from '../../core/stores/stocks.store';

export interface SectorTopStock {
  symbol: string;
  name: string;
  verdict: string;
  composite_score: number | null;
  fundamental_score: number | null;
  last_price: number | null;
}

export interface SectorFibWindow {
  ratio: number;
  label: string;
  date: string;
  months_away: number;
}

export interface SectorCycleItem {
  id: string;
  name: string;
  nse_index: string;
  nse_index_name: string;
  readiness_score: number;
  outlook: string;
  patterns?: {
    rrg: {
      quadrant: string;
      rs_ratio: number | null;
      rs_momentum: number | null;
    };
    squeeze: {
      active: boolean;
      bb_width_pct: number | null;
      label: string;
    };
    breadth: {
      pct_bullish_stocks: number;
      label: string;
    };
    index_patterns: {
      name: string;
      bias: string;
      confidence?: number | null;
    }[];
  };
  quality: {
    stock_count: number;
    analyzed_count: number;
    avg_fundamental: number | null;
    avg_technical: number | null;
    avg_composite: number | null;
    bullish_pct: number;
    quality_score: number;
    quality_grade: string;
    top_stocks: SectorTopStock[];
  };
  trend: {
    index_available: boolean;
    index_level: number | null;
    nse_start_year: number | null;
    ret_1m: number | null;
    ret_3m: number | null;
    ret_6m: number | null;
    ret_1y: number | null;
    ret_3y: number | null;
    rs_3m_vs_nifty: number | null;
    rs_6m_vs_nifty: number | null;
    above_50dma: boolean | null;
    above_200dma: boolean | null;
    rsi_14: number | null;
    trend_regime: string;
  };
  cycle: {
    phase: string;
    months_from_trough: number | null;
    months_from_peak: number | null;
    history_100y: {
      source: string;
      years_covered: number;
      start_year: number;
      end_year: number;
      avg_cycle_years: number;
      avg_expansion_months: number;
      avg_contraction_months: number;
      avg_bull_gain_pct: number;
      cagr_100y_pct: number;
      best_months: string[];
      live_100y_loaded: boolean;
    };
  };
  fibonacci: {
    price: {
      swing_low: number | null;
      swing_low_date: string;
      swing_high: number | null;
      swing_high_date: string;
      retrace_from_high_pct: number | null;
      fib_236: number | null;
      fib_382: number | null;
      fib_500: number | null;
      fib_618: number | null;
      fib_ext_1272: number | null;
      fib_ext_1618: number | null;
      zone: string;
    } | null;
    time: {
      next_run_window: string;
      fib_time_ratio: number | null;
      in_fib_turn_window: boolean;
      projected_windows: SectorFibWindow[];
    };
  };
}

export interface SectorIndexSnapshot {
  id: string;
  sector_name: string;
  ticker: string;
  index_name: string;
  available: boolean;
  level: number | null;
  prev_close: number | null;
  day_change_pts: number | null;
  day_change_pct: number | null;
  date: string | null;
  nifty_weight_pct: number;
  nifty_contribution_pts: number | null;
}

export interface MarketIndicesSummary {
  nifty_50: SectorIndexSnapshot;
  sensex?: SectorIndexSnapshot;
  bank_nifty: SectorIndexSnapshot;
  net_derived_nifty_pts: number;
  advancing_sectors: number;
  declining_sectors: number;
  sector_indices: SectorIndexSnapshot[];
}

interface SectorCyclesResponse {
  generated_at: string;
  data_sources: {
    stock_quality: string;
    nse_indices: string;
    secular_100y: string;
  };
  market_indices?: MarketIndicesSummary;
  sectors: SectorCycleItem[];
}

@Component({
  selector: 'app-sector-cycles',
  standalone: true,
  imports: [CommonModule, StoxGridComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- Grid cell templates MUST live outside @if blocks for ViewChild static:true -->
    <ng-template #sectorNameTpl let-row>
      <div class="sec-name-cell">
        <span class="sec-name-main">{{ row.name }}</span>
        <span class="sec-name-sub">{{ row.nse_index_name }} &bull; {{ row.quality.stock_count }} stocks</span>
      </div>
    </ng-template>

    <ng-template #qualityTpl let-row>
      <span class="score-pill" [class.high-score]="row.quality.quality_score >= 65">
        {{ row.quality.quality_grade }} ({{ row.quality.quality_score }})
      </span>
    </ng-template>

    <ng-template #trendTpl let-row>
      <span class="stage-badge" [ngClass]="trendBadgeClass(row.trend.trend_regime)">
        {{ row.trend.trend_regime }}
      </span>
    </ng-template>

    <ng-template #rrgTpl let-row>
      <span class="stage-badge" [ngClass]="rrgBadgeClass(row.patterns?.rrg?.quadrant || 'NEUTRAL')">
        {{ row.patterns?.rrg?.quadrant || 'NEUTRAL' }}
      </span>
    </ng-template>

    <ng-template #ret3mTpl let-row>
      <span class="col-mono" [class.accent-green]="(row.trend.ret_3m ?? 0) > 0" [class.accent-red]="(row.trend.ret_3m ?? 0) < 0">
        {{ formatPct(row.trend.ret_3m) }}
      </span>
    </ng-template>

    <ng-template #rs3mTpl let-row>
      <span class="col-mono" [class.accent-green]="(row.trend.rs_3m_vs_nifty ?? 0) > 0" [class.accent-red]="(row.trend.rs_3m_vs_nifty ?? 0) < 0">
        {{ formatPct(row.trend.rs_3m_vs_nifty) }}
      </span>
    </ng-template>

    <ng-template #cyclePhaseTpl let-row>
      <div class="cycle-cell">
        <span class="category-badge">{{ row.cycle.phase }}</span>
        <span class="cycle-sub">{{ row.cycle.history_100y.avg_cycle_years }}Y avg cycle</span>
      </div>
    </ng-template>

    <ng-template #fibWindowTpl let-row>
      <span class="trig-chip" [class.fib-active]="row.fibonacci.time.in_fib_turn_window || row.fibonacci.time.next_run_window === 'RUNNING NOW'">
        {{ row.fibonacci.time.next_run_window }}
      </span>
    </ng-template>

    <ng-template #readinessTpl let-row>
      <span class="score-pill" [class.high-score]="row.readiness_score >= 68">
        {{ row.readiness_score }}
      </span>
    </ng-template>

    <ng-template #outlookTpl let-row>
      <span class="verdict-pill" [ngClass]="outlookClass(row.outlook)">
        {{ row.outlook }}
      </span>
    </ng-template>

    <div class="sector-cycles-page">
      <!-- Header Banner -->
      <div class="stox-banner-wrap">
        <div class="stox-banner-card stox-banner-card--emerald">
          <div class="stox-banner-header">
            <div class="stox-banner-title-block">
              <h2 class="stox-banner-heading">🌀 Sector Quality, 100-Year Cycle &amp; Fibonacci Timing</h2>
              <div class="stox-banner-sub">
                Combines NSE constituent quality, live sectoral index trends vs Nifty 50,
                100-year secular cycles (1926–Present), and Fibonacci price/time windows to spot when each sector will run.
              </div>
            </div>
            <div class="stox-banner-controls">
              <button
                type="button"
                class="refresh-btn"
                [disabled]="loading()"
                (click)="loadData(true)"
                title="Refresh 100-year cycle data and live NSE sectoral indices"
              >
                {{ loading() ? '⏳ Refreshing…' : '🔄 Refresh Live Data' }}
              </button>
            </div>
          </div>

          <div class="meta-strip" *ngIf="dataSources() as ds">
            <span class="meta-chip">📊 {{ ds.stock_quality }}</span>
            <span class="meta-chip">📈 {{ ds.nse_indices }}</span>
            <span class="meta-chip">🕰️ {{ ds.secular_100y }}</span>
          </div>
        </div>
      </div>

      <!-- Error / Loading -->
      @if (error()) {
        <div class="status-box status-error">⚠️ {{ error() }}</div>
      } @else if (loading() && sectors().length === 0) {
        <div class="status-box">⏳ Computing sector quality, 100-year cycles &amp; Fibonacci timing windows…</div>
      } @else {
        <!-- Today's Index Derivation: Nifty 50, Bank Nifty & All Sectoral Indices -->
        @if (marketIndices(); as mi) {
          <div class="indices-panel">
            <div class="indices-header">
              <div>
                <h3 class="indices-title">📊 Today's Index Derivation — Nifty 50, Sensex, Bank Nifty &amp; All Sectoral Indices</h3>
                <div class="indices-sub">
                  Shows how Nifty 50, BSE Sensex &amp; Bank Nifty are driven by each NSE sectoral index (click any index to inspect its cycle)
                  @if (mi.nifty_50.date) {
                    <span> &bull; As of <strong>{{ mi.nifty_50.date }}</strong></span>
                  }
                </div>
              </div>
              <div class="indices-breadth">
                <span class="breadth-pill breadth-up">▲ {{ mi.advancing_sectors }} Up</span>
                <span class="breadth-pill breadth-down">▼ {{ mi.declining_sectors }} Down</span>
                <span class="breadth-pill breadth-net" [class.pos]="mi.net_derived_nifty_pts >= 0" [class.neg]="mi.net_derived_nifty_pts < 0">
                  Derived Nifty: {{ mi.net_derived_nifty_pts >= 0 ? '+' : '' }}{{ mi.net_derived_nifty_pts | number:'1.1-1' }} pts
                </span>
              </div>
            </div>

            <!-- Headline Benchmarks: Nifty 50, BSE Sensex & Bank Nifty -->
            <div class="bench-row">
              <div class="bench-card bench-card--primary">
                <div class="bench-top">
                  <span class="bench-name">{{ mi.nifty_50.index_name }}</span>
                  <span class="bench-ticker">{{ mi.nifty_50.ticker }}</span>
                </div>
                <div class="bench-val">
                  {{ mi.nifty_50.level !== null ? (mi.nifty_50.level | number:'1.2-2') : '—' }}
                </div>
                <div class="bench-chg" [class.pos]="(mi.nifty_50.day_change_pct ?? 0) >= 0" [class.neg]="(mi.nifty_50.day_change_pct ?? 0) < 0">
                  @if (mi.nifty_50.day_change_pts !== null && mi.nifty_50.day_change_pct !== null) {
                    {{ mi.nifty_50.day_change_pts >= 0 ? '+' : '' }}{{ mi.nifty_50.day_change_pts | number:'1.1-1' }} pts ({{ formatPct(mi.nifty_50.day_change_pct) }})
                  } @else {
                    Offline / No daily change
                  }
                </div>
              </div>

              @if (mi.sensex; as sx) {
                <div class="bench-card bench-card--sensex">
                  <div class="bench-top">
                    <span class="bench-name">{{ sx.index_name }}</span>
                    <span class="bench-ticker">{{ sx.ticker }}</span>
                  </div>
                  <div class="bench-val">
                    {{ sx.level !== null ? (sx.level | number:'1.2-2') : '—' }}
                  </div>
                  <div class="bench-chg" [class.pos]="(sx.day_change_pct ?? 0) >= 0" [class.neg]="(sx.day_change_pct ?? 0) < 0">
                    @if (sx.day_change_pts !== null && sx.day_change_pct !== null) {
                      {{ sx.day_change_pts >= 0 ? '+' : '' }}{{ sx.day_change_pts | number:'1.1-1' }} pts ({{ formatPct(sx.day_change_pct) }})
                    } @else {
                      Offline / No daily change
                    }
                  </div>
                </div>
              }

              <div class="bench-card bench-card--bank" (click)="selectSectorById('banking_fin')">
                <div class="bench-top">
                  <span class="bench-name">{{ mi.bank_nifty.index_name }}</span>
                  <span class="bench-ticker">{{ mi.bank_nifty.ticker }} &bull; ~{{ mi.bank_nifty.nifty_weight_pct }}% Nifty wt</span>
                </div>
                <div class="bench-val">
                  {{ mi.bank_nifty.level !== null ? (mi.bank_nifty.level | number:'1.2-2') : '—' }}
                </div>
                <div class="bench-chg" [class.pos]="(mi.bank_nifty.day_change_pct ?? 0) >= 0" [class.neg]="(mi.bank_nifty.day_change_pct ?? 0) < 0">
                  @if (mi.bank_nifty.day_change_pts !== null && mi.bank_nifty.day_change_pct !== null) {
                    {{ mi.bank_nifty.day_change_pts >= 0 ? '+' : '' }}{{ mi.bank_nifty.day_change_pts | number:'1.1-1' }} pts ({{ formatPct(mi.bank_nifty.day_change_pct) }})
                    @if (mi.bank_nifty.nifty_contribution_pts !== null) {
                      <span class="contrib-tag">→ {{ mi.bank_nifty.nifty_contribution_pts >= 0 ? '+' : '' }}{{ mi.bank_nifty.nifty_contribution_pts | number:'1.1-1' }} Nifty pts</span>
                    }
                  } @else {
                    Offline / No daily change
                  }
                </div>
              </div>
            </div>

            <!-- All Sectoral Indices Grid -->
            <div class="sec-idx-grid">
              @for (idx of mi.sector_indices; track idx.ticker) {
                <button
                  type="button"
                  class="sec-idx-card"
                  [class.sec-idx-card--active]="selectedId() === idx.id"
                  (click)="selectSectorById(idx.id)"
                  [title]="idx.sector_name + ' (' + idx.ticker + ')'"
                >
                  <div class="sic-top">
                    <span class="sic-name">{{ idx.index_name }}</span>
                    <span class="sic-wt">{{ idx.nifty_weight_pct }}%</span>
                  </div>
                  <div class="sic-mid">
                    <span class="sic-lvl">{{ idx.level !== null ? (idx.level | number:'1.1-1') : '—' }}</span>
                    <span class="sic-pct" [class.pos]="(idx.day_change_pct ?? 0) >= 0" [class.neg]="(idx.day_change_pct ?? 0) < 0">
                      {{ formatPct(idx.day_change_pct) }}
                    </span>
                  </div>
                  <div class="sic-bot">
                    <span class="sic-ticker">{{ idx.ticker }}</span>
                    @if (idx.nifty_contribution_pts !== null) {
                      <span class="sic-contrib" [class.pos]="idx.nifty_contribution_pts >= 0" [class.neg]="idx.nifty_contribution_pts < 0">
                        {{ idx.nifty_contribution_pts >= 0 ? '+' : '' }}{{ idx.nifty_contribution_pts | number:'1.1-1' }} pts
                      </span>
                    }
                  </div>
                </button>
              }
            </div>
          </div>
        }

        <!-- Main Ranking Grid -->
        <div class="grid-section">
          <app-stox-grid
            [data]="sectors()"
            [columns]="columns"
            [defaultSort]="defaultSort"
            [clickable]="true"
            emptyText="No sector cycle data available."
            (rowClick)="selectSector($event)"
          ></app-stox-grid>
        </div>

        <!-- Selected Sector Deep-Dive Panel -->
        @if (selectedSector(); as sec) {
          <div class="detail-panel">
            <div class="detail-header">
              <div>
                <h3 class="detail-title">{{ sec.name }} — Cycle &amp; Fibonacci Deep Dive</h3>
                <div class="detail-sub">
                  Index: <strong>{{ sec.nse_index_name }}</strong> ({{ sec.nse_index }})
                  <span *ngIf="sec.trend.index_level"> &bull; Level: <strong>{{ sec.trend.index_level | number:'1.1-1' }}</strong></span>
                  <span *ngIf="sec.trend.nse_start_year"> &bull; NSE History since {{ sec.trend.nse_start_year }}</span>
                </div>
              </div>
              <span class="verdict-pill" [ngClass]="outlookClass(sec.outlook)">{{ sec.outlook }}</span>
            </div>

            <div class="detail-cards">
              <!-- Card 1: Sector Quality -->
              <div class="d-card">
                <div class="d-card-title">🏆 Sector Quality (NSE Constituents)</div>
                <div class="kv-grid">
                  <div class="kv"><span>Quality Grade</span><strong>{{ sec.quality.quality_grade }} ({{ sec.quality.quality_score }}/100)</strong></div>
                  <div class="kv"><span>Stocks Analyzed</span><strong>{{ sec.quality.analyzed_count }} / {{ sec.quality.stock_count }}</strong></div>
                  <div class="kv"><span>Avg Fundamental</span><strong>{{ sec.quality.avg_fundamental ?? '—' }}</strong></div>
                  <div class="kv"><span>Avg Technical</span><strong>{{ sec.quality.avg_technical ?? '—' }}</strong></div>
                  <div class="kv"><span>Avg Composite</span><strong>{{ sec.quality.avg_composite ?? '—' }}</strong></div>
                  <div class="kv"><span>Bullish Breadth</span><strong class="accent-green">{{ sec.quality.bullish_pct }}%</strong></div>
                </div>
              </div>

              <!-- Card 2: Trend & Relative Strength -->
              <div class="d-card">
                <div class="d-card-title">📈 Trend &amp; Relative Strength vs Nifty 50</div>
                <div class="kv-grid">
                  <div class="kv"><span>Trend Regime</span><strong>{{ sec.trend.trend_regime }}</strong></div>
                  <div class="kv"><span>RSI (14)</span><strong>{{ sec.trend.rsi_14 ?? '—' }}</strong></div>
                  <div class="kv"><span>1M / 3M Return</span><strong>{{ formatPct(sec.trend.ret_1m) }} / {{ formatPct(sec.trend.ret_3m) }}</strong></div>
                  <div class="kv"><span>6M / 1Y Return</span><strong>{{ formatPct(sec.trend.ret_6m) }} / {{ formatPct(sec.trend.ret_1y) }}</strong></div>
                  <div class="kv"><span>RS vs Nifty (3M / 6M)</span><strong>{{ formatPct(sec.trend.rs_3m_vs_nifty) }} / {{ formatPct(sec.trend.rs_6m_vs_nifty) }}</strong></div>
                  <div class="kv"><span>50 / 200 DMA</span><strong>{{ sec.trend.above_50dma ? 'Above' : 'Below' }} / {{ sec.trend.above_200dma ? 'Above' : 'Below' }}</strong></div>
                </div>
              </div>

              <!-- Card 2b: RRG Rotation, Index Chart Patterns & Volatility Squeeze -->
              @if (sec.patterns; as pat) {
                <div class="d-card">
                  <div class="d-card-title">📐 Rotation, Index Patterns &amp; Squeeze</div>
                  <div class="kv-grid">
                    <div class="kv"><span>RRG Quadrant</span><strong [ngClass]="rrgBadgeClass(pat.rrg.quadrant)">{{ pat.rrg.quadrant }}</strong></div>
                    <div class="kv"><span>RS-Ratio / Mom</span><strong>{{ pat.rrg.rs_ratio ?? '—' }} / {{ pat.rrg.rs_momentum ?? '—' }}</strong></div>
                    <div class="kv"><span>Volatility Squeeze</span><strong>{{ pat.squeeze.label }} ({{ pat.squeeze.bb_width_pct !== null ? pat.squeeze.bb_width_pct + '%' : '—' }})</strong></div>
                    <div class="kv"><span>Breadth Thrust</span><strong>{{ pat.breadth.label }} ({{ pat.breadth.pct_bullish_stocks }}% bullish)</strong></div>
                    <div class="kv kv-wide">
                      <span>Index Chart Patterns</span>
                      <strong>
                        @if (pat.index_patterns.length > 0) {
                          @for (p of pat.index_patterns; track p.name) {
                            <span class="micro-tag">{{ p.name }} ({{ p.bias }})</span>
                          }
                        } @else {
                          No active breakout pattern
                        }
                      </strong>
                    </div>
                  </div>
                </div>
              }

              <!-- Card 3: 100-Year Secular Cycle -->
              <div class="d-card">
                <div class="d-card-title">🕰️ 100-Year Secular Cycle ({{ sec.cycle.history_100y.start_year }}–{{ sec.cycle.history_100y.end_year }})</div>
                <div class="kv-grid">
                  <div class="kv"><span>Current Phase</span><strong>{{ sec.cycle.phase }}</strong></div>
                  <div class="kv"><span>Avg Full Cycle</span><strong>{{ sec.cycle.history_100y.avg_cycle_years }} Years</strong></div>
                  <div class="kv"><span>Avg Expansion</span><strong>{{ sec.cycle.history_100y.avg_expansion_months }} Months</strong></div>
                  <div class="kv"><span>Avg Contraction</span><strong>{{ sec.cycle.history_100y.avg_contraction_months }} Months</strong></div>
                  <div class="kv"><span>Median Bull Gain</span><strong class="accent-green">+{{ sec.cycle.history_100y.avg_bull_gain_pct }}%</strong></div>
                  <div class="kv"><span>100Y CAGR / Best Mos</span><strong>{{ sec.cycle.history_100y.cagr_100y_pct }}% &bull; {{ sec.cycle.history_100y.best_months.join(', ') }}</strong></div>
                </div>
              </div>

              <!-- Card 4: Fibonacci Price & Time -->
              <div class="d-card">
                <div class="d-card-title">🌀 Fibonacci Price &amp; Time Windows</div>
                <div class="kv-grid" *ngIf="sec.fibonacci.price as fp">
                  <div class="kv"><span>Current Fib Zone</span><strong class="accent-sky">{{ fp.zone }}</strong></div>
                  <div class="kv"><span>Swing Low → High</span><strong>{{ fp.swing_low }} ({{ fp.swing_low_date }}) → {{ fp.swing_high }} ({{ fp.swing_high_date }})</strong></div>
                  <div class="kv"><span>Fib 38.2% / 50.0%</span><strong>{{ fp.fib_382 }} / {{ fp.fib_500 }}</strong></div>
                  <div class="kv"><span>Fib 61.8% (Golden)</span><strong>{{ fp.fib_618 }}</strong></div>
                  <div class="kv"><span>Upside Ext 127.2% / 161.8%</span><strong class="accent-green">{{ fp.fib_ext_1272 }} / {{ fp.fib_ext_1618 }}</strong></div>
                  <div class="kv"><span>Next Run Window</span><strong class="accent-green">{{ sec.fibonacci.time.next_run_window }}</strong></div>
                </div>
                <div class="fib-timeline" *ngIf="sec.fibonacci.time.projected_windows.length > 0">
                  <span
                    class="fib-pill"
                    *ngFor="let w of sec.fibonacci.time.projected_windows"
                    [class.fib-pill-now]="w.months_away >= -2 && w.months_away <= 2"
                  >
                    {{ w.label }}: {{ w.date }}
                  </span>
                </div>
              </div>
            </div>

            <!-- Top Constituent Stocks -->
            <div class="top-stocks-bar" *ngIf="sec.quality.top_stocks.length > 0">
              <div class="top-stocks-label">Top Quality NSE Stocks in {{ sec.name }} (click to open):</div>
              <div class="top-stocks-chips">
                <button
                  type="button"
                  class="stock-chip"
                  *ngFor="let st of sec.quality.top_stocks"
                  (click)="openStock(st.symbol)"
                >
                  <span class="sc-sym">{{ st.symbol }}</span>
                  <span class="sc-score" *ngIf="st.composite_score !== null">Score {{ st.composite_score }}</span>
                  <span class="sc-verdict">{{ st.verdict }}</span>
                </button>
              </div>
            </div>
          </div>
        }
      }
    </div>
  `,
  styles: [`
    .sector-cycles-page {
      padding: 16px 20px 32px;
      display: flex;
      flex-direction: column;
      gap: 16px;
      max-width: 1600px;
      width: 100%;
      margin: 0 auto;
      box-sizing: border-box;
    }

    .refresh-btn {
      background: rgba(16, 185, 129, 0.16);
      border: 1px solid rgba(16, 185, 129, 0.4);
      color: #34d399;
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 0.76rem;
      font-weight: 700;
      cursor: pointer;
    }
    .refresh-btn:disabled { opacity: 0.6; cursor: wait; }

    .meta-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 10px;
    }
    .meta-chip {
      font-size: 0.7rem;
      color: #94a3b8;
      background: rgba(255, 255, 255, 0.04);
      border: 1px solid rgba(255, 255, 255, 0.08);
      padding: 3px 9px;
      border-radius: 999px;
    }

    .status-box {
      padding: 24px;
      text-align: center;
      border-radius: 12px;
      background: rgba(15, 23, 42, 0.7);
      border: 1px solid rgba(148, 163, 184, 0.2);
      color: #e2e8f0;
      font-weight: 600;
    }
    .status-error { border-color: rgba(239, 68, 68, 0.4); color: #fca5a5; }

    .sec-name-cell { display: flex; flex-direction: column; gap: 2px; }
    .sec-name-main { font-weight: 700; color: #f8fafc; font-size: 0.82rem; }
    .sec-name-sub { font-size: 0.68rem; color: #94a3b8; }

    .cycle-cell { display: flex; flex-direction: column; gap: 2px; }
    .cycle-sub { font-size: 0.66rem; color: #94a3b8; }

    .fib-active {
      background: rgba(16, 185, 129, 0.18) !important;
      border-color: rgba(16, 185, 129, 0.5) !important;
      color: #34d399 !important;
    }

    .trend-up { background: rgba(16, 185, 129, 0.16); color: #34d399; border-color: rgba(16, 185, 129, 0.35); }
    .trend-mid { background: rgba(245, 158, 11, 0.16); color: #fbbf24; border-color: rgba(245, 158, 11, 0.35); }
    .trend-down { background: rgba(239, 68, 68, 0.16); color: #f87171; border-color: rgba(239, 68, 68, 0.35); }

    .detail-panel {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(56, 189, 248, 0.25);
      border-radius: 14px;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .detail-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .detail-title { margin: 0; font-size: 1rem; color: #f8fafc; }
    .detail-sub { font-size: 0.76rem; color: #94a3b8; margin-top: 2px; }

    .detail-cards {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 12px;
    }
    .d-card {
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 10px;
      padding: 12px 14px;
    }
    .d-card-title {
      font-size: 0.78rem;
      font-weight: 700;
      color: #7dd3fc;
      margin-bottom: 10px;
    }
    .kv-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px 12px;
    }
    .kv {
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .kv span { font-size: 0.66rem; color: #94a3b8; }
    .kv strong { font-size: 0.76rem; color: #e2e8f0; }

    .fib-timeline {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 10px;
      padding-top: 8px;
      border-top: 1px solid rgba(255, 255, 255, 0.07);
    }
    .fib-pill {
      font-size: 0.66rem;
      font-family: 'JetBrains Mono', monospace;
      padding: 2px 7px;
      border-radius: 6px;
      background: rgba(56, 189, 248, 0.1);
      border: 1px solid rgba(56, 189, 248, 0.25);
      color: #bae6fd;
    }
    .fib-pill-now {
      background: rgba(16, 185, 129, 0.22);
      border-color: rgba(16, 185, 129, 0.6);
      color: #34d399;
      font-weight: 700;
    }

    .top-stocks-bar {
      display: flex;
      flex-direction: column;
      gap: 8px;
      padding-top: 6px;
      border-top: 1px solid rgba(255, 255, 255, 0.07);
    }
    .top-stocks-label { font-size: 0.74rem; font-weight: 600; color: #94a3b8; }
    .top-stocks-chips { display: flex; flex-wrap: wrap; gap: 8px; }
    .stock-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      background: rgba(56, 189, 248, 0.1);
      border: 1px solid rgba(56, 189, 248, 0.3);
      color: #e0f2fe;
      padding: 5px 10px;
      border-radius: 8px;
      font-size: 0.74rem;
      font-weight: 600;
      cursor: pointer;
    }
    .stock-chip:hover { background: rgba(56, 189, 248, 0.2); }
    .sc-sym { font-family: 'JetBrains Mono', monospace; font-weight: 700; }
    .sc-score { color: #34d399; font-size: 0.7rem; }
    .sc-verdict { color: #fbbf24; font-size: 0.66rem; }

    :host-context([data-theme='light']) .sec-name-main,
    :host-context([data-theme='light']) .detail-title,
    :host-context([data-theme='light']) .kv strong { color: #0f172a; }
    :host-context([data-theme='light']) .detail-panel { background: #ffffff; border-color: #cbd5e1; }
    :host-context([data-theme='light']) .d-card { background: #f8fafc; border-color: #e2e8f0; }
    :host-context([data-theme='light']) .d-card-title { color: #0369a1; }
    :host-context([data-theme='light']) .stock-chip { background: #e0f2fe; color: #0369a1; border-color: #7dd3fc; }

    /* Today's Index Derivation Panel */
    .indices-panel {
      background: rgba(15, 23, 42, 0.72);
      border: 1px solid rgba(56, 189, 248, 0.22);
      border-radius: 14px;
      padding: 14px 16px;
      margin-bottom: 16px;
    }
    .indices-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 12px;
    }
    .indices-title { margin: 0; font-size: 0.96rem; font-weight: 700; color: #f8fafc; }
    .indices-sub { font-size: 0.74rem; color: #94a3b8; margin-top: 2px; }
    .indices-breadth { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .breadth-pill {
      font-size: 0.72rem;
      font-weight: 700;
      padding: 3px 9px;
      border-radius: 999px;
      font-family: 'JetBrains Mono', monospace;
    }
    .breadth-up { background: rgba(16, 185, 129, 0.16); color: #34d399; }
    .breadth-down { background: rgba(244, 63, 94, 0.16); color: #fb7185; }
    .breadth-net { background: rgba(56, 189, 248, 0.14); color: #7dd3fc; }
    .bench-row {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 10px;
      margin-bottom: 12px;
    }
    .bench-card {
      background: rgba(30, 41, 59, 0.75);
      border: 1px solid rgba(148, 163, 184, 0.2);
      border-radius: 10px;
      padding: 10px 14px;
    }
    .bench-card--primary { border-left: 3px solid #38bdf8; }
    .bench-card--sensex { border-left: 3px solid #f59e0b; }
    .bench-card--bank { border-left: 3px solid #a78bfa; cursor: pointer; }
    .bench-card--bank:hover { border-color: rgba(167, 139, 250, 0.6); }
    .bench-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .bench-name { font-weight: 700; font-size: 0.86rem; color: #f8fafc; }
    .bench-ticker { font-size: 0.7rem; color: #94a3b8; font-family: 'JetBrains Mono', monospace; }
    .bench-val { font-size: 1.25rem; font-weight: 800; color: #f8fafc; font-family: 'JetBrains Mono', monospace; margin: 2px 0; }
    .bench-chg { font-size: 0.78rem; font-weight: 600; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .contrib-tag { font-size: 0.7rem; padding: 1px 6px; border-radius: 6px; background: rgba(15, 23, 42, 0.6); }
    .sec-idx-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
      gap: 8px;
    }
    .sec-idx-card {
      text-align: left;
      background: rgba(30, 41, 59, 0.55);
      border: 1px solid rgba(148, 163, 184, 0.16);
      border-radius: 9px;
      padding: 8px 10px;
      cursor: pointer;
      transition: border-color 0.15s, background 0.15s;
    }
    .sec-idx-card:hover { background: rgba(56, 189, 248, 0.1); border-color: rgba(56, 189, 248, 0.4); }
    .sec-idx-card--active { border-color: #38bdf8; background: rgba(56, 189, 248, 0.14); }
    .sic-top, .sic-mid, .sic-bot { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
    .sic-name { font-size: 0.76rem; font-weight: 700; color: #e2e8f0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .sic-wt { font-size: 0.66rem; color: #94a3b8; font-family: 'JetBrains Mono', monospace; }
    .sic-mid { margin: 4px 0 2px; }
    .sic-lvl { font-size: 0.82rem; font-weight: 700; color: #f8fafc; font-family: 'JetBrains Mono', monospace; }
    .sic-pct { font-size: 0.76rem; font-weight: 700; font-family: 'JetBrains Mono', monospace; }
    .sic-ticker { font-size: 0.64rem; color: #64748b; font-family: 'JetBrains Mono', monospace; }
    .sic-contrib { font-size: 0.68rem; font-weight: 600; font-family: 'JetBrains Mono', monospace; }
    .pos { color: #34d399 !important; }
    .neg { color: #fb7185 !important; }
    :host-context([data-theme='light']) .indices-panel { background: #ffffff; border-color: #cbd5e1; }
    :host-context([data-theme='light']) .indices-title,
    :host-context([data-theme='light']) .bench-name,
    :host-context([data-theme='light']) .bench-val,
    :host-context([data-theme='light']) .sic-name,
    :host-context([data-theme='light']) .sic-lvl { color: #0f172a; }
    :host-context([data-theme='light']) .bench-card,
    :host-context([data-theme='light']) .sec-idx-card { background: #f8fafc; border-color: #e2e8f0; }
  `],
})
export class SectorCyclesComponent implements OnInit {
  @ViewChild('sectorNameTpl', { static: true }) sectorNameTpl!: TemplateRef<any>;
  @ViewChild('qualityTpl', { static: true }) qualityTpl!: TemplateRef<any>;
  @ViewChild('trendTpl', { static: true }) trendTpl!: TemplateRef<any>;
  @ViewChild('rrgTpl', { static: true }) rrgTpl!: TemplateRef<any>;
  @ViewChild('ret3mTpl', { static: true }) ret3mTpl!: TemplateRef<any>;
  @ViewChild('rs3mTpl', { static: true }) rs3mTpl!: TemplateRef<any>;
  @ViewChild('cyclePhaseTpl', { static: true }) cyclePhaseTpl!: TemplateRef<any>;
  @ViewChild('fibWindowTpl', { static: true }) fibWindowTpl!: TemplateRef<any>;
  @ViewChild('readinessTpl', { static: true }) readinessTpl!: TemplateRef<any>;
  @ViewChild('outlookTpl', { static: true }) outlookTpl!: TemplateRef<any>;

  loading = signal<boolean>(false);
  error = signal<string | null>(null);
  sectors = signal<SectorCycleItem[]>([]);
  marketIndices = signal<MarketIndicesSummary | null>(null);
  dataSources = signal<SectorCyclesResponse['data_sources'] | null>(null);
  selectedId = signal<string | null>(null);

  selectedSector = computed<SectorCycleItem | null>(() => {
    const list = this.sectors();
    if (!list.length) return null;
    const id = this.selectedId();
    return list.find((s) => s.id === id) ?? list[0];
  });

  columns: StoxGridColumn<SectorCycleItem>[] = [];
  defaultSort = [{ id: 'readiness', desc: true }];

  ngOnInit(): void {
    this.columns = [
      {
        id: 'name',
        header: 'Sector',
        accessorFn: (r) => r.name,
        cellTemplate: this.sectorNameTpl,
        sortable: true,
      },
      {
        id: 'quality',
        header: 'Quality',
        accessorFn: (r) => r.quality.quality_score,
        cellTemplate: this.qualityTpl,
        sortable: true,
        align: 'center',
      },
      {
        id: 'trend',
        header: 'Trend Regime',
        accessorFn: (r) => r.trend.trend_regime,
        cellTemplate: this.trendTpl,
        sortable: true,
        align: 'center',
      },
      {
        id: 'rrg',
        header: 'RRG Rotation',
        accessorFn: (r) => r.patterns?.rrg?.quadrant || 'NEUTRAL',
        cellTemplate: this.rrgTpl,
        sortable: true,
        align: 'center',
      },
      {
        id: 'ret_3m',
        header: '3M Ret',
        accessorFn: (r) => r.trend.ret_3m ?? -999,
        cellTemplate: this.ret3mTpl,
        sortable: true,
        align: 'right',
      },
      {
        id: 'rs_3m',
        header: 'RS vs Nifty',
        accessorFn: (r) => r.trend.rs_3m_vs_nifty ?? -999,
        cellTemplate: this.rs3mTpl,
        sortable: true,
        align: 'right',
      },
      {
        id: 'cycle',
        header: '100Y Cycle Phase',
        accessorFn: (r) => r.cycle.phase,
        cellTemplate: this.cyclePhaseTpl,
        sortable: true,
      },
      {
        id: 'fib_window',
        header: 'Fib Run Window',
        accessorFn: (r) => r.fibonacci.time.next_run_window,
        cellTemplate: this.fibWindowTpl,
        sortable: true,
      },
      {
        id: 'readiness',
        header: 'Readiness',
        accessorFn: (r) => r.readiness_score,
        cellTemplate: this.readinessTpl,
        sortable: true,
        align: 'center',
      },
      {
        id: 'outlook',
        header: 'Actionable Outlook',
        accessorFn: (r) => r.outlook,
        cellTemplate: this.outlookTpl,
        sortable: true,
      },
    ];

    void this.loadData(false);
  }

  async loadData(forceRefresh: boolean): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const url = forceRefresh ? '/api/sector-cycles?refresh=1' : '/api/sector-cycles';
      const resp = await fetch(url);
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const data = (await resp.json()) as SectorCyclesResponse;
      this.sectors.set(data.sectors ?? []);
      this.marketIndices.set(data.market_indices ?? null);
      this.dataSources.set(data.data_sources ?? null);
      if (!this.selectedId() && data.sectors?.length) {
        this.selectedId.set(data.sectors[0].id);
      }
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to load sector cycles');
    } finally {
      this.loading.set(false);
    }
  }

  selectSector(row: SectorCycleItem): void {
    this.selectedId.set(row.id);
  }

  selectSectorById(id: string): void {
    if (this.sectors().some((s) => s.id === id)) {
      this.selectedId.set(id);
    }
  }

  openStock(symbol: string): void {
    stocksStore.selectSymbol(symbol);
  }

  formatPct(val: number | null): string {
    if (val === null || val === undefined) return '—';
    return `${val > 0 ? '+' : ''}${val.toFixed(1)}%`;
  }

  trendBadgeClass(regime: string): string {
    if (regime.includes('UPTREND') || regime.includes('REVERSAL')) return 'trend-up';
    if (regime.includes('DOWNTREND')) return 'trend-down';
    return 'trend-mid';
  }

  rrgBadgeClass(quadrant: string): string {
    if (quadrant === 'LEADING' || quadrant === 'IMPROVING') return 'trend-up';
    if (quadrant === 'LAGGING') return 'trend-down';
    return 'trend-mid';
  }

  outlookClass(outlook: string): string {
    if (outlook.includes('RUNNING') || outlook.includes('ACCUMULATE')) return 'trend-up';
    if (outlook.includes('WAIT') || outlook.includes('LATE')) return 'trend-down';
    return 'trend-mid';
  }
}
