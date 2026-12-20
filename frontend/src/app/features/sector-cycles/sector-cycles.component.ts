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
import { STOX_UI_COMPONENTS } from '../../shared/ui';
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
  imports: [CommonModule, StoxGridComponent, ...STOX_UI_COMPONENTS],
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
      <stox-banner
        heading="🌀 Sector Quality, 100-Year Cycle & Fibonacci Timing"
        subtitle="Combines NSE constituent quality, live sectoral index trends vs Nifty 50, 100-year secular cycles (1926–Present), and Fibonacci price/time windows to spot when each sector will run."
        tone="emerald"
      >
        <button
          actions
          type="button"
          class="refresh-btn"
          [disabled]="loading()"
          (click)="loadData(true)"
          title="Refresh 100-year cycle data and live NSE sectoral indices"
        >
          {{ loading() ? '⏳ Refreshing…' : '🔄 Refresh Live Data' }}
        </button>
        <div meta class="meta-strip" *ngIf="dataSources() as ds">
          <span class="meta-chip">📊 {{ ds.stock_quality }}</span>
          <span class="meta-chip">📈 {{ ds.nse_indices }}</span>
          <span class="meta-chip">🕰️ {{ ds.secular_100y }}</span>
        </div>
      </stox-banner>

      <!-- Error / Loading -->
      @if (error()) {
        <stox-status-box tone="error">⚠️ {{ error() }}</stox-status-box>
      } @else if (loading() && sectors().length === 0) {
        <stox-status-box tone="loading">⏳ Computing sector quality, 100-year cycles &amp; Fibonacci timing windows…</stox-status-box>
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

        <!-- Side-by-Side Split Layout: Ranking Grid (Left) + Cycle & Fibonacci Deep Dive (Right) -->
        <div class="cycles-split-layout">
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

              <!-- Card 4: Graphical Fibonacci Price & Time Chart -->
              <div class="d-card d-card--wide">
                <div class="d-card-title-row">
                  <div class="d-card-title">🌀 Fibonacci Retracement, Extension &amp; Time-Cycle Chart</div>
                  <div class="fib-header-pills" *ngIf="sec.fibonacci.price as fp">
                    @if (fibGraphic(); as fg) {
                      <stox-badge [tone]="fg.trendTone">{{ fg.trendLabel }}</stox-badge>
                    }
                    <span class="fib-zone-chip">{{ fp.zone }}</span>
                    <span class="fib-next-chip">Next Window: {{ sec.fibonacci.time.next_run_window }}</span>
                  </div>
                </div>

                @if (fibGraphic(); as fg) {
                  <div class="fib-graphic-wrap">
                    <!-- Graphical Price Retracement & Extension Ladder SVG -->
                    <svg class="fib-svg" viewBox="0 0 640 260" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Fibonacci Price Retracement and Extension Chart">
                      <defs>
                        <linearGradient id="fibGoldenGrad" x1="0" y1="0" x2="1" y2="0">
                          <stop offset="0%" stop-color="#f59e0b" stop-opacity="0.18" />
                          <stop offset="100%" stop-color="#f59e0b" stop-opacity="0.06" />
                        </linearGradient>
                        <linearGradient id="fibExtGrad" x1="0" y1="0" x2="1" y2="0">
                          <stop offset="0%" stop-color="#10b981" stop-opacity="0.16" />
                          <stop offset="100%" stop-color="#10b981" stop-opacity="0.04" />
                        </linearGradient>
                        <marker id="fibTrendArrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                          <path d="M 0 1.5 L 9 5 L 0 8.5 z" [attr.fill]="fg.trendColor" />
                        </marker>
                      </defs>

                      <!-- Shaded Upside Extension Zone (100% -> 161.8%) -->
                      <rect
                        x="92"
                        [attr.y]="fg.extZoneTop"
                        width="446"
                        [attr.height]="fg.extZoneHeight"
                        fill="url(#fibExtGrad)"
                        rx="4"
                      />

                      <!-- Shaded Golden Pocket Zone (50% -> 61.8%) -->
                      <rect
                        x="92"
                        [attr.y]="fg.goldenZoneTop"
                        width="446"
                        [attr.height]="fg.goldenZoneHeight"
                        fill="url(#fibGoldenGrad)"
                        rx="4"
                      />

                      <!-- Horizontal Fibonacci Level Lines -->
                      @for (lvl of fg.levels; track lvl.key) {
                        <g class="fib-lvl-row">
                          <line
                            x1="92"
                            [attr.y1]="lvl.y"
                            x2="538"
                            [attr.y2]="lvl.y"
                            [attr.stroke]="lvl.color"
                            [attr.stroke-width]="lvl.emphasis ? 1.6 : 1"
                            [attr.stroke-dasharray]="lvl.dashed ? '4 4' : null"
                            stroke-opacity="0.75"
                          />
                          <text x="84" [attr.y]="lvl.y + 4" text-anchor="end" class="fib-svg-label" [attr.fill]="lvl.color">
                            {{ lvl.label }}
                          </text>
                          <text x="546" [attr.y]="lvl.y + 4" text-anchor="start" class="fib-svg-price" [attr.fill]="lvl.color">
                            {{ lvl.price | number:'1.0-1' }}
                          </text>
                        </g>
                      }

                      <!-- Chronological Color-Coded Trend Wave with Arrowhead -->
                      <path
                        [attr.d]="fg.wavePath"
                        fill="none"
                        [attr.stroke]="fg.trendColor"
                        stroke-width="2.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                        marker-end="url(#fibTrendArrow)"
                      />

                      <!-- Swing Low Dot -->
                      <circle [attr.cx]="fg.lowPt.x" [attr.cy]="fg.lowPt.y" r="4.5" fill="#ef4444" stroke="#0f172a" stroke-width="1.5" />
                      <text [attr.x]="fg.lowPt.x" [attr.y]="fg.lowPt.y + 14" text-anchor="middle" class="fib-svg-meta">
                        Low {{ fg.lowDate }}
                      </text>

                      <!-- Swing High Dot -->
                      <circle [attr.cx]="fg.highPt.x" [attr.cy]="fg.highPt.y" r="4.5" fill="#10b981" stroke="#0f172a" stroke-width="1.5" />
                      <text [attr.x]="fg.highPt.x" [attr.y]="fg.highPt.y - 8" text-anchor="middle" class="fib-svg-meta">
                        High {{ fg.highDate }}
                      </text>

                      <!-- Current Index Level Marker -->
                      @if (fg.curPt; as cp) {
                        <line x1="92" [attr.y1]="cp.y" x2="538" [attr.y2]="cp.y" [attr.stroke]="fg.trendColor" stroke-width="1.2" stroke-dasharray="2 3" stroke-opacity="0.7" />
                        <circle [attr.cx]="cp.x" [attr.cy]="cp.y" r="8" [attr.fill]="fg.trendColor" fill-opacity="0.22" />
                        <circle [attr.cx]="cp.x" [attr.cy]="cp.y" r="4.5" [attr.fill]="fg.trendColor" stroke="#ffffff" stroke-width="1.5" />
                        <rect [attr.x]="cp.x - 46" [attr.y]="cp.y - 25" width="92" height="18" rx="8" [attr.fill]="fg.trendColor" />
                        <text [attr.x]="cp.x" [attr.y]="cp.y - 13" text-anchor="middle" class="fib-svg-cur">
                          {{ fg.trendArrow }} {{ cp.price | number:'1.0-0' }}
                        </text>
                      }
                    </svg>

                    <!-- Graphical Fibonacci Time-Cycle Timeline SVG -->
                    @if (fg.timeNodes.length > 0) {
                      <div class="fib-time-section">
                        <div class="fib-time-title">Fibonacci Time-Cycle Turn Windows</div>
                        <svg class="fib-time-svg" viewBox="0 0 640 72" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Fibonacci Time Windows">
                          <line x1="36" y1="34" x2="604" y2="34" class="fib-time-axis" stroke-width="2" />
                          @for (tn of fg.timeNodes; track tn.label) {
                            <g>
                              <circle
                                [attr.cx]="tn.x"
                                cy="34"
                                [attr.r]="tn.isNow ? 6.5 : 5"
                                [attr.fill]="tn.isNow ? '#10b981' : '#38bdf8'"
                              />
                              <text [attr.x]="tn.x" y="18" text-anchor="middle" class="fib-time-lbl" [class.fib-time-lbl--now]="tn.isNow">
                                {{ tn.label }}
                              </text>
                              <text [attr.x]="tn.x" y="56" text-anchor="middle" class="fib-time-date">
                                {{ tn.date }}
                              </text>
                            </g>
                          }
                        </svg>
                      </div>
                    }
                  </div>
                } @else {
                  <div class="fib-empty-note">Fibonacci price levels unavailable for this sector index.</div>
                }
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
        </div>
      }
    </div>
  `,
  styles: [`
    .sector-cycles-page {
      padding: 14px 16px 28px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      width: 100%;
      max-width: none;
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

    .cycles-split-layout {
      display: grid;
      grid-template-columns: minmax(460px, 1.05fr) minmax(460px, 1fr);
      gap: 16px;
      align-items: start;
    }

    .cycles-split-layout .grid-section {
      min-width: 0;
    }

    .detail-panel {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(56, 189, 248, 0.25);
      border-radius: 14px;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-width: 0;
      position: sticky;
      top: 76px;
      max-height: calc(100vh - 96px);
      overflow-y: auto;
      scrollbar-width: thin;
    }

    @media (max-width: 1199px) {
      .cycles-split-layout {
        grid-template-columns: 1fr;
      }
      .detail-panel {
        position: static;
        max-height: none;
        overflow-y: visible;
      }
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
    .d-card--wide {
      grid-column: 1 / -1;
    }
    .d-card-title-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 10px;
    }
    .d-card-title-row .d-card-title {
      margin-bottom: 0;
    }
    .fib-header-pills {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .fib-zone-chip,
    .fib-next-chip {
      font-size: 0.68rem;
      font-weight: 700;
      padding: 2px 9px;
      border-radius: 999px;
    }
    .fib-zone-chip {
      background: rgba(56, 189, 248, 0.16);
      color: #7dd3fc;
      border: 1px solid rgba(56, 189, 248, 0.35);
    }
    .fib-next-chip {
      background: rgba(16, 185, 129, 0.16);
      color: #34d399;
      border: 1px solid rgba(16, 185, 129, 0.35);
    }
    .fib-graphic-wrap {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .fib-svg {
      width: 100%;
      max-height: 270px;
      display: block;
      background: rgba(2, 6, 23, 0.35);
      border: 1px solid rgba(148, 163, 184, 0.14);
      border-radius: 10px;
    }
    .fib-svg-label {
      font-family: 'JetBrains Mono', monospace;
      font-size: 10.5px;
      font-weight: 700;
    }
    .fib-svg-price {
      font-family: 'JetBrains Mono', monospace;
      font-size: 10.5px;
      font-weight: 600;
    }
    .fib-svg-meta {
      font-size: 9.5px;
      font-weight: 600;
      fill: #cbd5e1;
    }
    .fib-svg-cur {
      font-family: 'JetBrains Mono', monospace;
      font-size: 9.5px;
      font-weight: 700;
      fill: #ffffff;
    }
    .fib-time-section {
      padding-top: 6px;
      border-top: 1px solid rgba(148, 163, 184, 0.14);
    }
    .fib-time-title {
      font-size: 0.72rem;
      font-weight: 700;
      color: #94a3b8;
      margin-bottom: 4px;
    }
    .fib-time-svg {
      width: 100%;
      max-height: 76px;
      display: block;
    }
    .fib-time-axis {
      stroke: rgba(148, 163, 184, 0.35);
    }
    .fib-time-lbl {
      font-size: 10.5px;
      font-weight: 700;
      fill: #cbd5e1;
    }
    .fib-time-lbl--now {
      fill: #34d399;
    }
    .fib-time-date {
      font-family: 'JetBrains Mono', monospace;
      font-size: 9.5px;
      fill: #94a3b8;
    }
    .fib-empty-note {
      font-size: 0.78rem;
      color: #94a3b8;
      padding: 12px 0;
    }

    :host-context([data-theme='light']) .fib-svg {
      background: #f8fafc;
      border-color: rgba(41, 37, 36, 0.14);
    }
    :host-context([data-theme='light']) .fib-zone-chip {
      background: #e0f2fe;
      color: #0369a1;
      border-color: rgba(3, 105, 161, 0.3);
    }
    :host-context([data-theme='light']) .fib-next-chip {
      background: #d1fae5;
      color: #065f46;
      border-color: rgba(5, 150, 105, 0.3);
    }
    :host-context([data-theme='light']) .fib-svg-meta,
    :host-context([data-theme='light']) .fib-time-lbl {
      fill: #334155;
    }
    :host-context([data-theme='light']) .fib-time-lbl--now {
      fill: #047857;
    }
    :host-context([data-theme='light']) .fib-time-title,
    :host-context([data-theme='light']) .fib-empty-note {
      color: #475569;
    }
    :host-context([data-theme='light']) .fib-time-date {
      fill: #475569;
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
    .sic-ticker { font-size: 0.64rem; color: var(--text-muted); font-family: 'JetBrains Mono', monospace; }
    .sic-contrib { font-size: 0.68rem; font-weight: 600; font-family: 'JetBrains Mono', monospace; }
    .pos { color: var(--accent-green) !important; }
    .neg { color: var(--accent-red) !important; }
    :host-context([data-theme='light']) .indices-panel { background: #ffffff; border-color: #cbd5e1; }
    :host-context([data-theme='light']) .indices-title,
    :host-context([data-theme='light']) .bench-name,
    :host-context([data-theme='light']) .bench-val,
    :host-context([data-theme='light']) .sic-name,
    :host-context([data-theme='light']) .sic-lvl { color: #0f172a; }
    :host-context([data-theme='light']) .bench-card,
    :host-context([data-theme='light']) .sec-idx-card { background: #f8fafc; border-color: #e2e8f0; }
    :host-context([data-theme='light']) .meta-chip,
    :host-context([data-theme='light']) .indices-sub,
    :host-context([data-theme='light']) .indices-sub span,
    :host-context([data-theme='light']) .indices-sub strong,
    :host-context([data-theme='light']) .bench-ticker,
    :host-context([data-theme='light']) .sic-wt,
    :host-context([data-theme='light']) .sec-name-sub,
    :host-context([data-theme='light']) .cycle-sub,
    :host-context([data-theme='light']) .detail-sub,
    :host-context([data-theme='light']) .top-stocks-label,
    :host-context([data-theme='light']) .kv span,
    :host-context([data-theme='light']) .metric-box span { color: var(--text-muted) !important; }
    :host-context([data-theme='light']) .contrib-tag { background: var(--tone-neutral-bg); color: var(--tone-success-fg); }
    :host-context([data-theme='light']) .breadth-pill.breadth-up { background: var(--tone-success-bg); color: var(--tone-success-fg); }
    :host-context([data-theme='light']) .breadth-pill.breadth-down { background: var(--tone-danger-bg); color: var(--tone-danger-fg); }
    :host-context([data-theme='light']) .breadth-pill.breadth-net.pos { background: var(--tone-info-bg); color: var(--tone-success-fg); }
    :host-context([data-theme='light']) .sc-verdict { color: var(--tone-warning-fg) !important; }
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

  readonly fibGraphic = computed(() => {
    const sec = this.selectedSector();
    const fp = sec?.fibonacci?.price;
    if (!sec || !fp || fp.swing_low === null || fp.swing_high === null || fp.swing_high <= fp.swing_low) {
      return null;
    }

    const topPad = 24;
    const botPad = 228;
    const minPrice = fp.swing_low;
    const maxPrice = Math.max(
      fp.fib_ext_1618 ?? fp.swing_high,
      fp.swing_high,
      sec.trend.index_level ?? fp.swing_high
    );
    const span = Math.max(maxPrice - minPrice, 1);
    const yOf = (price: number): number =>
      Math.round((botPad - ((price - minPrice) / span) * (botPad - topPad)) * 10) / 10;

    const rawLevels: Array<{
      key: string;
      label: string;
      price: number | null;
      color: string;
      dashed?: boolean;
      emphasis?: boolean;
    }> = [
      { key: '1618', label: '161.8% Ext', price: fp.fib_ext_1618, color: '#10b981', dashed: true },
      { key: '1272', label: '127.2% Ext', price: fp.fib_ext_1272, color: '#10b981', dashed: true },
      { key: '100', label: '100% High', price: fp.swing_high, color: '#0284c7', emphasis: true },
      { key: '236', label: '23.6%', price: fp.fib_236, color: '#64748b', dashed: true },
      { key: '382', label: '38.2%', price: fp.fib_382, color: '#0ea5e9', dashed: true },
      { key: '500', label: '50.0%', price: fp.fib_500, color: '#d97706', emphasis: true },
      { key: '618', label: '61.8% Gold', price: fp.fib_618, color: '#d97706', emphasis: true },
      { key: '0', label: '0% Low', price: fp.swing_low, color: '#ef4444', emphasis: true },
    ];

    const levels = rawLevels
      .filter((l): l is typeof l & { price: number } => l.price !== null && l.price !== undefined)
      .map((l) => ({ ...l, y: yOf(l.price) }));

    const yHigh = yOf(fp.swing_high);
    const yExtTop = yOf(fp.fib_ext_1618 ?? fp.swing_high);
    const y50 = yOf(fp.fib_500 ?? (fp.swing_low + fp.swing_high) / 2);
    const y618 = yOf(fp.fib_618 ?? fp.swing_low);

    const highFirst = Boolean(fp.swing_high_date && fp.swing_low_date && fp.swing_high_date < fp.swing_low_date);
    const lowPt = { x: highFirst ? 315 : 145, y: yOf(fp.swing_low) };
    const highPt = { x: highFirst ? 145 : 315, y: yHigh };
    const curPrice = sec.trend.index_level;
    const curPt = curPrice !== null && curPrice !== undefined ? { x: 465, y: yOf(curPrice), price: curPrice } : null;

    const firstPt = highFirst ? highPt : lowPt;
    const secondPt = highFirst ? lowPt : highPt;
    const wavePath = curPt
      ? `M ${firstPt.x} ${firstPt.y} L ${secondPt.x} ${secondPt.y} L ${curPt.x - 6} ${curPt.y}`
      : `M ${firstPt.x} ${firstPt.y} L ${secondPt.x} ${secondPt.y}`;

    const regime = (sec.trend.trend_regime || '').toUpperCase();
    const isUp = regime.includes('UPTREND') || regime.includes('REVERSAL');
    const isDown = regime.includes('DOWNTREND');
    const trendTone: 'success' | 'danger' | 'warning' = isUp ? 'success' : isDown ? 'danger' : 'warning';
    const trendColor = isUp ? '#059669' : isDown ? '#dc2626' : '#d97706';
    const trendArrow = isUp ? '↗' : isDown ? '↘' : '→';
    const retStr = sec.trend.ret_3m !== null ? ` (${sec.trend.ret_3m > 0 ? '+' : ''}${sec.trend.ret_3m.toFixed(1)}% 3M)` : '';
    const trendLabel = `${trendArrow} ${isUp ? 'UPTREND' : isDown ? 'DOWNTREND' : 'SIDEWAYS'}${retStr}`;

    const windows = sec.fibonacci.time?.projected_windows ?? [];
    const timeNodes = windows.map((w, i) => {
      const x = windows.length === 1 ? 320 : Math.round(70 + (i / (windows.length - 1)) * 500);
      return {
        label: w.label,
        date: w.date,
        x,
        isNow: w.months_away >= -2 && w.months_away <= 2,
      };
    });

    return {
      levels,
      extZoneTop: Math.min(yExtTop, yHigh),
      extZoneHeight: Math.max(Math.abs(yHigh - yExtTop), 2),
      goldenZoneTop: Math.min(y50, y618),
      goldenZoneHeight: Math.max(Math.abs(y618 - y50), 2),
      lowPt,
      highPt,
      curPt,
      lowDate: fp.swing_low_date || '',
      highDate: fp.swing_high_date || '',
      wavePath,
      trendTone,
      trendColor,
      trendArrow,
      trendLabel,
      timeNodes,
    };
  });
}
