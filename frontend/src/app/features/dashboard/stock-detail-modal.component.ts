/**
 * Stock detail modal: Complete feature parity with Jinja Level-3 Deep-Dive modal.
 * Includes:
 *  - Header with symbol, name, sector, verdict badge, Re-Analyze stock button, and close.
 *  - Interactive Candlestick chart with Bollinger bands, SMA 50, and 30D/60D/90D time tabs.
 *  - 4-Quadrant analysis grid:
 *      1. Detected Technical Patterns (score, direction, pivot, target, SL, R:R)
 *      2. Upcoming Corporate Catalysts & Event Risks (earnings, dividend, actions, impact)
 *      3. Fundamental Valuation & Balance Sheet Solvency (P/E, PEG, D/E, current ratio, solvency, backlog)
 *      4. Institutional Volume Flow & Structural Swing Levels (20D U/D ratio, 20D swing floor/hurdle, 60D range, 52W high/low)
 *  - Verified Corporate Business Activity & Operations Digest (News sentiment & operations events)
 *  - Long-Term Wealth & Compounder Horizon (Rating, 3Y Target & upside, moat, thesis, peer buttons)
 *  - Full Master Synthesizer AI Report (Markdown formatted tables, key rationale, trade plan)
 */

import { Component, Input, OnInit, OnDestroy, HostListener, signal, computed, ViewChild, ElementRef, TemplateRef, AfterViewInit, effect } from '@angular/core';
import { CommonModule } from '@angular/common';
import { stocksStore } from '../../core/stores/stocks.store';
import { apiService } from '../../core/services/api.service';
import { Stock, Candle, PatternResult, ChartInterval, ChartMode, ValuationChartData } from '../../core/models/stock.model';
import { verdictInfo, getStockBucket } from '../../core/utils/verdict';
import { bestPrice, fmtPrice, fmtChg } from '../../core/utils/price';
import { parseMarkdown } from '../../core/utils/markdown';
import { formatDate } from '../../core/utils/date';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { TvChartComponent } from '../../shared/tv-chart/tv-chart.component';
import { PositionSizerComponent } from '../../shared/position-sizer/position-sizer.component';

interface ConfirmationCheckItem {
  label: string;
  status: 'bullish' | 'bearish' | 'neutral';
  detail: string;
  group: 'breakout' | 'technical' | 'evidence';
}

interface ChartProjection {
  patternName: string;
  setupStage?: string;
  entryWindow?: string;
  direction: 'Bullish' | 'Bearish';
  isPreBreakout: boolean;
  triggerPrice: number;
  targetPrice: number;
  targetLow: number;
  stopLoss: number;
  upsidePct: number;
  summary: string;
}

interface EmaCrossEvent {
  pair: '5×13' | '13×26';
  type: 'bullish' | 'bearish';
  date: string;
  barsAgo: number;
  index: number;
}

interface EmaMetrics {
  ema5: (number | null)[];
  ema13: (number | null)[];
  ema26: (number | null)[];
  crossovers: EmaCrossEvent[];
  latestCross: EmaCrossEvent | null;
  alignment: 'bullish' | 'bearish' | 'mixed';
  lastEma5: number | null;
  lastEma13: number | null;
  lastEma26: number | null;
}

interface RecHistoryEntry {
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

interface RecHistorySummary {
  calls: number;
  green: number;
  red: number;
  neutral: number;
  pending: number;
}

@Component({
  selector: 'app-stock-detail-modal',
  standalone: true,
  imports: [CommonModule, StoxGridComponent, TvChartComponent, PositionSizerComponent],
  template: `
    <!-- Recommendation History Grid Cell Templates (outside *ngIf so static ViewChild resolves) -->
    <ng-template #recDateCell let-row>
      <span class="col-mono rec-date">{{ fmtRecDate(row.as_of_date) }}</span>
    </ng-template>

    <ng-template #recVerdictCell let-row>
      <div class="rec-verdict-cell">
        <span class="verdict-pill" [ngClass]="recVerdictClass(row.verdict)">{{ row.verdict || 'HOLD' }}</span>
        <span class="rec-conf" *ngIf="row.confidence_pct != null">{{ row.confidence_pct }}%</span>
        <span class="rec-lt-chip" *ngIf="row.long_term_verdict">LT: {{ row.long_term_verdict }}</span>
      </div>
    </ng-template>

    <ng-template #recPriceCell let-row>
      <div class="rec-price-cell col-mono">
        <span>{{ row.price != null ? ('Rs.' + (row.price | number:'1.2-2')) : 'N/A' }}</span>
        <small *ngIf="row.day_change_pct != null" [class.text-green]="row.day_change_pct > 0" [class.text-red]="row.day_change_pct < 0">
          {{ row.day_change_pct > 0 ? '+' : '' }}{{ row.day_change_pct }}% day
        </small>
      </div>
    </ng-template>

    <ng-template #recLevelsCell let-row>
      <div class="rec-levels-cell col-mono">
        <span *ngIf="row.target != null" class="text-green">T: Rs.{{ row.target | number:'1.2-2' }}</span>
        <span *ngIf="row.stop != null" class="text-red">SL: Rs.{{ row.stop | number:'1.2-2' }}</span>
        <span *ngIf="row.breakout_trigger != null" class="text-sky">Trig: Rs.{{ row.breakout_trigger | number:'1.2-2' }}</span>
        <span *ngIf="row.target == null && row.stop == null" class="col-muted">—</span>
      </div>
    </ng-template>

    <ng-template #recPatternCell let-row>
      <div class="rec-pattern-cell">
        <span class="stage-badge" *ngIf="row.setup_stage">{{ row.setup_stage }}</span>
        <span class="rec-pat-name">{{ row.chart_pattern || 'Price Action / Quant' }}</span>
        <span class="proj-line" *ngIf="row.projection_summary" [title]="row.projection_summary">{{ row.projection_summary }}</span>
      </div>
    </ng-template>

    <ng-template #recOutcomeCell let-row>
      <div class="rec-outcome-cell">
        <span
          class="upside-pill"
          [class.upside-pill--neg]="(row.return_since_pct ?? 0) < 0"
          *ngIf="row.return_since_pct != null; else pendingRet"
        >
          {{ row.return_since_pct > 0 ? '+' : '' }}{{ row.return_since_pct }}%
        </span>
        <ng-template #pendingRet>
          <span class="rec-pending-tag">Pending</span>
        </ng-template>
        <span class="rec-outcome-badge" [ngClass]="'res-badge-' + row.result">
          {{ recOutcomeLabel(row) }}
        </span>
        <small class="col-muted" *ngIf="row.sessions_since > 0">{{ row.sessions_since }}d</small>
      </div>
    </ng-template>

    <div class="modal-overlay" [class.is-full]="fullscreen()" [class.standalone-page]="standalonePage" *ngIf="selectedStock as s" (click)="!standalonePage && closeModal()">
      <div class="modal-card" (click)="$event.stopPropagation()">
        
        <!-- Redesigned Page Hero Header (full-page research layout) -->
        <header class="detail-hero-header" [class.detail-hero-standalone]="standalonePage">
          <div class="hero-left">
            <div class="hero-top-meta">
              <button class="hero-back-btn" (click)="closeModal()" [title]="standalonePage ? 'Close Tab (Esc)' : 'Back to Dashboard (Esc)'">
                ← {{ standalonePage ? 'Close Tab' : 'Back' }}
              </button>
              <span class="hero-exchange-chip">{{ s.company_profile?.exchange || 'NSE' }}</span>
              <span class="hero-sector-chip" *ngIf="s.company_profile?.sector || s.sector">{{ s.company_profile?.sector || s.sector }}</span>
              <span class="hero-industry-chip" *ngIf="s.company_profile?.industry || s.sub_sector">{{ s.company_profile?.industry || s.sub_sector }}</span>
            </div>
            <div class="hero-title-row">
              <span class="hero-symbol-badge">{{ s.symbol }}</span>
              <h1 class="hero-company-name">{{ s.company_profile?.name || s.name }}</h1>
            </div>
            <div class="hero-price-row" *ngIf="heroPriceInfo as hp">
              <span class="hero-price-val col-mono" *ngIf="hp.price !== null">{{ hp.priceFmt }}</span>
              <span class="hero-chg-pill col-mono" *ngIf="hp.chgFmt" [class.chg-up]="(hp.chg ?? 0) >= 0" [class.chg-down]="(hp.chg ?? 0) < 0">
                {{ hp.chgFmt }}
              </span>
              <span class="hero-mcap-inline" *ngIf="s.company_profile?.market_cap_cr">
                Mkt Cap: <b>{{ formatMarketCap(s.company_profile!.market_cap_cr) }}</b>
              </span>
            </div>
          </div>
          <div class="hero-actions-right">
            <div class="verdict-pill" [ngClass]="verdictClass">
              SIGNAL: {{ verdictLabel }}
            </div>
            <button class="btn-reanalyze" (click)="reAnalyze()" [disabled]="isAnalyzing()">
              {{ isAnalyzing() ? '⏳ Re-Analyzing...' : '⚡ Re-Analyze Stock' }}
            </button>
          </div>
        </header>

        <!-- Stale Data Warning Banner -->
        <div class="stale-data-banner" *ngIf="staleDataMessage as staleMsg">
          <span>⚠️ <strong>Stale Data:</strong> {{ staleMsg }}</span>
          <button type="button" class="stale-reanalyze-btn" (click)="reAnalyze()" [disabled]="isAnalyzing()">
            {{ isAnalyzing() ? 'Refreshing…' : '⚡ Refresh Now' }}
          </button>
        </div>

        <!-- 2-Column Body: Left = Main Deep-Dive, Right = Bullish/Bearish Confirmation Scorecard -->
        <div class="modal-two-col">
          <div class="modal-main-col">

        <!-- Company Overview & Competitive Intelligence Card (Monthly Cached in SQLite stocks table) -->
        <section class="company-profile-card" *ngIf="s.company_profile as cp">
          <div class="cp-header">
            <div class="cp-title-group">
              <span class="cp-icon">🏢</span>
              <h2 class="cp-heading">Company Overview &amp; Competitive Position</h2>
            </div>
            <span class="cp-updated-badge" *ngIf="cp.profile_updated_at" title="Automatically refreshed monthly in stocks table">
              Profile synced: {{ fmtRecDate(cp.profile_updated_at) }} · Monthly
            </span>
          </div>

          <div class="cp-about-block" *ngIf="cp.about">
            <p class="cp-about-text" [class.cp-about-clamped]="!aboutExpanded() && cp.about.length > 340">
              {{ cp.about }}
            </p>
            <button class="cp-read-more" *ngIf="cp.about.length > 340" (click)="toggleAbout()">
              {{ aboutExpanded() ? 'Show less ▲' : 'Read full description ▼' }}
            </button>
          </div>

          <div class="cp-facts-grid">
            <div class="cp-fact-item" *ngIf="cp.market_share">
              <span class="cp-fact-label">Market Share / Position</span>
              <span class="cp-fact-value cp-fact-highlight">{{ cp.market_share }}</span>
            </div>
            <div class="cp-fact-item" *ngIf="cp.market_cap_cr">
              <span class="cp-fact-label">Market Cap</span>
              <span class="cp-fact-value col-mono">{{ formatMarketCap(cp.market_cap_cr) }}</span>
            </div>
            <div class="cp-fact-item" *ngIf="cp.industry">
              <span class="cp-fact-label">Industry</span>
              <span class="cp-fact-value">{{ cp.industry }}</span>
            </div>
            <div class="cp-fact-item" *ngIf="cp.headquarters">
              <span class="cp-fact-label">Headquarters</span>
              <span class="cp-fact-value">{{ cp.headquarters }}</span>
            </div>
            <div class="cp-fact-item" *ngIf="cp.key_executive">
              <span class="cp-fact-label">Leadership</span>
              <span class="cp-fact-value">{{ cp.key_executive }}</span>
            </div>
            <div class="cp-fact-item" *ngIf="cp.employees">
              <span class="cp-fact-label">Employees</span>
              <span class="cp-fact-value col-mono">{{ cp.employees | number }}</span>
            </div>
            <div class="cp-fact-item" *ngIf="cp.website">
              <span class="cp-fact-label">Website</span>
              <a class="cp-fact-link" [href]="cp.website" target="_blank" rel="noopener noreferrer">{{ cleanWebsite(cp.website) }} ↗</a>
            </div>
          </div>

          <div class="cp-competitors-row" *ngIf="cp.competitors && cp.competitors.length > 0">
            <span class="cp-comp-label">Key Listed Competitors:</span>
            <div class="cp-comp-chips">
              <button
                class="cp-comp-chip"
                *ngFor="let comp of cp.competitors"
                (click)="openPeer(comp.symbol)"
                [title]="'Open ' + comp.symbol + ' (' + comp.name + ')'"
              >
                <span class="cp-comp-sym">{{ comp.symbol }}</span>
                <span class="cp-comp-name" *ngIf="comp.name && comp.name !== comp.symbol">{{ comp.name }}</span>
              </button>
            </div>
          </div>
        </section>

        <!-- Automated Trigger-Crossed Callout (when price >= breakout trigger) -->
        <div class="detail-trigger-banner" *ngIf="triggerCrossBanner() as tb" [class.intraday]="!tb.dailyConfirmed">
          <div class="dtb-top">
            <span class="dtb-pill" [class.intraday]="!tb.dailyConfirmed">
              {{ tb.dailyConfirmed ? '✅ TRIGGER CROSSED (DAILY CLOSE)' : '⚡ LIVE INTRADAY TRIGGER CROSS' }}
            </span>
            <strong class="dtb-title">{{ tb.patternName }}</strong>
            <span class="dtb-ft" [class.high]="tb.followThroughGrade === 'HIGH'">
              Follow-Through: {{ tb.followThroughScore }}/100 ({{ tb.followThroughGrade }})
            </span>
          </div>
          <div class="dtb-levels col-mono">
            <span>Trigger: <b>Rs.{{ tb.triggerPrice | number:'1.2-2' }}</b></span>
            <span>Current: <b class="text-green">Rs.{{ tb.currentPrice | number:'1.2-2' }} (+{{ tb.crossedPct | number:'1.1-1' }}%)</b></span>
            <span>Target: <b class="text-green">Rs.{{ tb.targetPrice | number:'1.2-2' }} (+{{ tb.profitPct | number:'1.1-1' }}% profit)</b></span>
            <span>Stop Loss: <b class="text-red">Rs.{{ tb.stopLoss | number:'1.2-2' }} (R:R {{ tb.rrRatio | number:'1.1-1' }}x)</b></span>
          </div>
          <div class="dtb-checks">
            <span>CLV {{ tb.clvPct }}%</span>
            <span *ngIf="tb.rvol != null">RVOL {{ tb.rvol | number:'1.1-1' }}x</span>
            <span>{{ tb.emaAligned ? 'EMA 5>13>26 Aligned' : 'EMA Mixed' }}</span>
          </div>
        </div>

        <!-- Interactive Chart Box (Price + Screener-style Valuation & Sales/Margin Charts) -->
        <div class="modal-chart-box">
          <div class="chart-controls">
            <!-- Chart Type Selector (Price | PE Ratio | More ▾) -->
            <div class="chart-mode-bar">
              <div class="tab-group chart-mode-group chart-mode-flat" title="Graph Type">
                <button class="tab-btn" [class.active]="chartMode() === 'price'" (click)="changeChartMode('price')">Price</button>
                <button *ngFor="let opt of allChartOptions" class="tab-btn" [class.active]="chartMode() === opt.value" (click)="changeChartMode(opt.value)">{{ opt.label }}</button>
              </div>

              <!-- Price Legend -->
              <div class="chart-legend" *ngIf="chartMode() === 'price'">
                <span class="legend-item"><span class="legend-color bb-color"></span> Bollinger Upper/Lower</span>
                <span class="legend-item"><span class="legend-color sma-color"></span> SMA 50</span>
                <span class="legend-item" *ngIf="showEmaCrossover()"><span class="legend-color ema5-color"></span> EMA 5</span>
                <span class="legend-item" *ngIf="showEmaCrossover()"><span class="legend-color ema13-color"></span> EMA 13</span>
                <span class="legend-item" *ngIf="showEmaCrossover()"><span class="legend-color ema26-color"></span> EMA 26</span>
                <span class="legend-item"><span class="legend-color bull-color"></span> Bullish Candle</span>
                <span class="legend-item"><span class="legend-color bear-color"></span> Bearish Candle</span>
                <span class="legend-item" *ngIf="showVolume()"><span class="legend-color vol-color"></span> Volume</span>
                <span class="legend-item" *ngIf="showProjection() && activeProjection()"><span class="legend-dash trig-color"></span> Buy Trigger</span>
                <span class="legend-item" *ngIf="showProjection() && activeProjection()"><span class="legend-dash proj-color"></span> 4W Projection</span>
                <span class="legend-item" *ngIf="showProjection() && activeProjection()"><span class="legend-dash sl-color"></span> Stop Loss</span>
              </div>

              <!-- Valuation / Sales & Margin Legend -->
              <div class="chart-legend" *ngIf="chartMode() !== 'price'">
                <ng-container *ngIf="chartMode() === 'sales_margin'; else ratioLegend">
                  <span class="legend-item"><span class="legend-color sales-bar-color"></span> Sales (₹ Cr)</span>
                  <span class="legend-item"><span class="legend-color bull-color"></span> OPM %</span>
                  <span class="legend-item"><span class="legend-dash sma-color"></span> NPM %</span>
                </ng-container>
                <ng-template #ratioLegend>
                  <span class="legend-item"><span class="legend-color val-line-color"></span> {{ activeChartTitle() }}</span>
                  <span class="legend-item"><span class="legend-dash sma-color"></span> Median {{ activeChartTitle() }}</span>
                </ng-template>
              </div>
            </div>

            <div class="chart-time-tabs">
              <div class="tab-group" title="Lookback Period (up to 5 Years)">
                <button class="tab-btn" [class.active]="chartDays() === 30" (click)="changeDays(30)">30D</button>
                <button class="tab-btn" [class.active]="chartDays() === 60" (click)="changeDays(60)">60D</button>
                <button class="tab-btn" [class.active]="chartDays() === 90" (click)="changeDays(90)">90D</button>
                <button class="tab-btn" [class.active]="chartDays() === 180" (click)="changeDays(180)">6M</button>
                <button class="tab-btn" [class.active]="chartDays() === 365" (click)="changeDays(365)">1Y</button>
                <button class="tab-btn" [class.active]="chartDays() === 1095" (click)="changeDays(1095)">3Y</button>
                <button class="tab-btn" [class.active]="chartDays() === 1825" (click)="changeDays(1825)">5Y</button>
              </div>
              <span
                class="duration-return-pill col-mono"
                *ngIf="chartMode() === 'price' && durationReturn() as dr"
                [class.ret-up]="dr.pct >= 0"
                [class.ret-down]="dr.pct < 0"
                [title]="dr.label + ' Range: Low ₹' + (dr.low | number:'1.2-2') + ' – High ₹' + (dr.high | number:'1.2-2') + ' (' + dr.startDate + ' → ' + dr.endDate + ')'"
              >
                <span class="dr-label">{{ dr.label }}:</span>
                <strong>{{ dr.pct >= 0 ? '+' : '' }}{{ dr.pct | number:'1.2-2' }}%</strong>
                <span class="dr-abs">({{ dr.abs >= 0 ? '+' : '' }}₹{{ dr.abs | number:'1.2-2' }})</span>
              </span>
              <ng-container *ngIf="chartMode() === 'price'">
                <div class="tab-group tick-group" title="Candle Tick Interval (15m to 1M)">
                  <span class="tick-label">Tick:</span>
                  <button
                    *ngFor="let t of tickOptions"
                    class="tab-btn"
                    [class.active]="chartInterval() === t.value"
                    (click)="changeInterval(t.value)"
                  >{{ t.label }}</button>
                </div>
                <button class="tab-btn ema-toggle" [class.active]="showEmaCrossover()" (click)="toggleEmaCrossover()" title="Toggle EMA Crossover (5, 13, 26)">
                  📈 EMA 5/13/26
                </button>
                <button class="tab-btn vol-toggle" [class.active]="showVolume()" (click)="toggleVolume()" title="Toggle Volume Pane">
                  📊 Volume
                </button>
                <button class="tab-btn proj-toggle" [class.active]="showProjection()" (click)="toggleProjection()" title="Toggle 4-Week Projection Overlay on Graph">
                  🚀 4W Projection
                </button>
              </ng-container>
            </div>
          </div>

          <!-- Valuation / Sales & Margin Summary Strip -->
          <div class="chart-ema-strip" *ngIf="chartMode() !== 'price' && valuationChartData() as vd">
            <span class="ema-align-pill ema-align-bullish">{{ vd.title || activeChartTitle() }}</span>
            <ng-container *ngIf="chartMode() === 'sales_margin'; else ratioSummary">
              <span class="ema-val-chip" *ngIf="vd.period_mode">Mode: <b>{{ vd.period_mode }}</b></span>
              <span class="ema-val-chip" *ngIf="vd.current != null">Latest Sales: <b>₹{{ vd.current | number:'1.0-1' }} Cr</b></span>
              <span class="ema-val-chip" *ngIf="vd.current_opm != null">OPM: <b class="text-green">{{ vd.current_opm | number:'1.1-1' }}%</b></span>
              <span class="ema-val-chip" *ngIf="vd.current_npm != null">NPM: <b>{{ vd.current_npm | number:'1.1-1' }}%</b></span>
            </ng-container>
            <ng-template #ratioSummary>
              <span class="ema-val-chip" *ngIf="vd.current != null">Current: <b>{{ fmtChartVal(vd.current, 2) }}</b></span>
              <span class="ema-val-chip" *ngIf="vd.median != null">Median: <b class="text-amber">{{ fmtChartVal(vd.median, 2) }}</b></span>
              <span class="ema-val-chip" *ngIf="vd.min != null && vd.max != null">Range: <b>{{ fmtChartVal(vd.min, 1) }} – {{ fmtChartVal(vd.max, 1) }}</b></span>
            </ng-template>
          </div>

          <div class="chart-ema-strip" *ngIf="chartMode() === 'price' && showEmaCrossover() && emaCrossoverStatus() as es">
            <span class="ema-align-pill" [ngClass]="'ema-align-' + es.alignment">
              {{ es.alignment === 'bullish' ? '▲ EMA 5 > 13 > 26 Bullish' : (es.alignment === 'bearish' ? '▼ EMA 5 < 13 < 26 Bearish' : '• EMA 5/13/26 Mixed') }}
            </span>
            <span class="ema-val-chip" *ngIf="es.lastEma5 != null">
              <i class="ema-dot ema5-color"></i> EMA5: <b>{{ es.lastEma5 | number:'1.2-2' }}</b>
            </span>
            <span class="ema-val-chip" *ngIf="es.lastEma13 != null">
              <i class="ema-dot ema13-color"></i> EMA13: <b>{{ es.lastEma13 | number:'1.2-2' }}</b>
            </span>
            <span class="ema-val-chip" *ngIf="es.lastEma26 != null">
              <i class="ema-dot ema26-color"></i> EMA26: <b>{{ es.lastEma26 | number:'1.2-2' }}</b>
            </span>
            <span class="ema-cross-pill" *ngIf="es.latestCross as lc" [ngClass]="'cross-' + lc.type">
              {{ lc.type === 'bullish' ? '▲' : '▼' }} {{ lc.pair }} {{ lc.type === 'bullish' ? 'Bull Cross' : 'Bear Cross' }} ({{ lc.barsAgo === 0 ? 'Today' : lc.barsAgo + ' bars ago' }})
            </span>
          </div>

          <div class="chart-note-bar" *ngIf="chartNote()">
            ℹ️ {{ chartNote() }}
          </div>

          <div class="chart-proj-banner" *ngIf="chartMode() === 'price' && showProjection() && activeProjection() as proj" [class.bear]="proj.direction === 'Bearish'">
            <div class="proj-banner-left">
              <span class="proj-banner-tag" [ngClass]="patternStageClass(proj.setupStage)">
                {{ proj.setupStage ? patternStageLabel(proj.setupStage, proj.entryWindow) : (proj.direction + ' Setup') }}
              </span>
              <strong class="proj-banner-name">{{ proj.patternName }}</strong>
              <span class="proj-banner-levels">
                {{ proj.direction === 'Bullish' ? 'Buy Above' : 'Breakdown <' }}: <b class="text-sky">Rs.{{ proj.triggerPrice | number:'1.2-2' }}</b>
                &bull; 4W Target: <b [class.text-green]="proj.direction === 'Bullish'" [class.text-red]="proj.direction === 'Bearish'">Rs.{{ proj.targetPrice | number:'1.2-2' }} ({{ proj.upsidePct >= 0 ? '+' : '' }}{{ proj.upsidePct | number:'1.1-1' }}%)</b>
                &bull; Stop: <b class="text-red">Rs.{{ proj.stopLoss | number:'1.2-2' }}</b>
              </span>
            </div>
            <div class="proj-banner-summary" *ngIf="proj.summary">{{ proj.summary }}</div>
          </div>

          <div class="canvas-wrapper">
            <canvas #chartCanvas (mousemove)="onChartMouseMove($event)" (mouseleave)="onChartMouseLeave()"></canvas>
            <div class="chart-loading-overlay" *ngIf="isLoadingChart()">
              <span>⏳ Loading {{ chartMode() === 'price' ? 'candlestick' : activeChartTitle() }} telemetry...</span>
            </div>
          </div>

          <div class="chart-tooltip-box">
            {{ chartTooltip() || (chartMode() === 'price' ? 'Hover cursor over candles or the 4-week projection cone to inspect OHLC & projected levels' : 'Hover cursor over the chart to inspect historical ' + activeChartTitle() + ' values') }}
          </div>

          <!-- Interactive TradingView Lightweight Charts (Pan/Zoom + Target/SL Lines) -->
          <div *ngIf="chartMode() === 'price' && candles().length > 0" style="margin-top: 12px;">
            <app-tv-chart
              [candles]="candles()"
              [symbol]="s.symbol"
              [height]="300"
              [entryPrice]="parsePriceNum(s.tech_output?.raw_indicators?.last_price)"
              [targetPrice]="parsePriceNum(s.synth_output?.structured_signal?.when_to_sell_target)"
              [stopLoss]="parsePriceNum(s.synth_output?.structured_signal?.stop_loss)"
            ></app-tv-chart>
          </div>
        </div>

        <!-- Interactive Position Sizer & 1-Click Trade Journal Logger -->
        <app-position-sizer
          [symbol]="s.symbol"
          [defaultEntry]="parsePriceNum(s.tech_output?.raw_indicators?.last_price) ?? 0"
          [defaultStopLoss]="parsePriceNum(s.synth_output?.structured_signal?.stop_loss) ?? 0"
          [defaultTarget]="parsePriceNum(s.synth_output?.structured_signal?.when_to_sell_target) ?? 0"
        ></app-position-sizer>

        <!-- 4-Quadrant Analysis Grid -->
        <div class="modal-details-grid">
          
          <!-- 1. Detected Technical Patterns -->
          <div class="detail-card">
            <div class="detail-card-title text-sky">
              <span>📐</span> Detected Technical Patterns &amp; Indicator Formations
            </div>
            <div class="patterns-container" *ngIf="s.patterns && s.patterns.length > 0; else noPatterns">
              <div class="pattern-item-card" *ngFor="let p of s.patterns" [ngClass]="'dir-' + (p.direction || 'Neutral').toLowerCase()">
                <div class="pattern-top">
                  <div class="pattern-title-group">
                    <strong class="pattern-name">{{ p.name }}</strong>
                    <span class="score-pill" *ngIf="p.quality_score">Score: {{ p.quality_score }}/100</span>
                    <span class="status-pill" *ngIf="p.status">{{ p.status }}</span>
                    <span class="stage-pill-modal" *ngIf="p.setup_stage" [ngClass]="patternStageClass(p.setup_stage)">
                      {{ patternStageLabel(p.setup_stage, p.entry_window) }}
                    </span>
                  </div>
                  <span class="dir-pill" [ngClass]="'pill-' + (p.direction || 'neutral').toLowerCase()">{{ p.type || p.direction }}</span>
                </div>
                <p class="pattern-proj-callout" *ngIf="p.projection_summary">🚀 {{ p.projection_summary }}</p>
                <p class="pattern-desc" *ngIf="p.description">{{ p.description }}</p>
                <div class="pattern-levels" *ngIf="p.breakout_trigger || p.entry_trigger || p.week4_target || p.target_price || p.stop_loss || p.risk_reward_ratio">
                  <span *ngIf="p.breakout_trigger || p.entry_trigger">Buy Above: <b class="text-sky">Rs.{{ p.breakout_trigger ?? p.entry_trigger }}</b></span>
                  <span *ngIf="p.week4_target">4W Target: <b class="text-green">Rs.{{ p.week4_target }}<ng-container *ngIf="p.week4_upside_pct"> (+{{ p.week4_upside_pct }}%)</ng-container></b></span>
                  <span *ngIf="p.target_price && p.target_price !== p.week4_target">Pattern Target: <b class="text-green">Rs.{{ p.target_price }}</b></span>
                  <span *ngIf="p.stop_loss">Stop Loss: <b class="text-red">Rs.{{ p.stop_loss }}</b></span>
                  <span *ngIf="p.risk_reward_ratio">R:R: <b class="text-sky">{{ p.risk_reward_ratio }}</b></span>
                </div>
              </div>
            </div>
            <ng-template #noPatterns>
              <p class="empty-text">No major reversal patterns confirmed. Consolidating within normal statistical deviation.</p>
            </ng-template>
          </div>

          <!-- 2. Upcoming Corporate Catalysts & Event Risks -->
          <div class="detail-card">
            <div class="detail-card-title text-sky">
              <span>📅</span> Upcoming Corporate Catalysts &amp; Event Risks
            </div>
            <div class="stats-list">
              <div class="stat-line">
                <span><b>📅 Next Results:</b> {{ s.events.earnings_date || 'TBD' }} <small class="text-muted" *ngIf="s.events.earnings_quarter">({{ s.events.earnings_quarter }})</small></span>
              </div>
              <div class="stat-line">
                <span><b>💰 Dividend Ex-Date:</b> {{ s.events.dividend_ex_date || 'N/A' }} | <b>Amount:</b> {{ s.events.dividend_amount || 'N/A' }}</span>
              </div>
              <div class="stat-line">
                <span><b>📢 Corporate Action:</b> {{ s.events.corporate_action || 'Board review & standard quarterly disclosure' }}</span>
              </div>
              <div class="stat-line">
                <span><b>⚡ Catalyst Impact:</b> <strong class="text-amber">{{ s.events.impact || 'Normal' }}</strong></span>
              </div>
            </div>
          </div>

          <!-- 3. Fundamental Valuation & Balance Sheet Solvency -->
          <div class="detail-card">
            <div class="detail-card-title text-sky">
              <span>⚖️</span> Fundamental Valuation &amp; Balance Sheet Solvency
            </div>
            <div class="stats-list" *ngIf="fundData() as f">
              <div class="stat-row-split">
                <span><b>⚖️ Valuation:</b> {{ f.valuation_assessment || 'Unavailable' }}</span>
                <span><b>P/E:</b> <code class="mono-code">{{ f.pe_ratio || 'N/A' }}</code> <span *ngIf="f.peg_ratio && f.peg_ratio !== 'N/A'">(PEG: <b class="text-sky">{{ f.peg_ratio }}</b>)</span></span>
              </div>
              <div class="stat-row-split">
                <span><b>🏦 Debt / Equity:</b> <code class="mono-code">{{ f.debt_to_equity || 'N/A' }}</code></span>
                <span><b>Current Ratio:</b> <code class="mono-code">{{ f.current_ratio || 'N/A' }}</code></span>
              </div>
              <div class="stat-line">
                <span><b>💵 Solvency:</b> <strong [style.color]="(f.net_cash_status || '').includes('Net Cash') ? '#34d399' : '#cbd5e1'">{{ f.net_cash_status || 'Data pending' }}</strong></span>
              </div>
              <div class="stat-line">
                <span><b>📦 Order Backlog / Catalyst:</b> <span class="text-light">{{ f.order_book_catalyst ? '📦 ' + f.order_book_catalyst : 'No major order backlog announced' }}</span></span>
              </div>

              <!-- Forensic Due Diligence & Recommendation Banner -->
              <div class="forensic-box" *ngIf="forensicData() as fd">
                <div class="forensic-header">
                  <span class="forensic-title">🔍 Due-Diligence Audit:</span>
                  <span class="forensic-verdict-badge">{{ fd.verdict_badge }}</span>
                </div>
                <div class="stat-row-split" *ngIf="fd.fair_value">
                  <span><b>🎯 Sustainable Value:</b> Rs. {{ fd.fair_value }}</span>
                  <span><b>Margin of Safety:</b> <b [style.color]="fd.margin_of_safety_pct > 0 ? '#34d399' : '#f87171'">{{ fd.margin_of_safety_pct > 0 ? '+' : '' }}{{ fd.margin_of_safety_pct }}%</b></span>
                </div>
                <div class="stat-row-split" *ngIf="fd.piotroski_f_score !== undefined || fd.debtor_days">
                  <span *ngIf="fd.piotroski_f_score !== undefined"><b>📐 Piotroski F-Score:</b> <b [style.color]="fd.piotroski_f_score >= 7 ? '#34d399' : (fd.piotroski_f_score <= 3 ? '#f87171' : '#f59e0b')">{{ fd.piotroski_f_score }}/9 <span *ngIf="fd.piotroski_rating">({{ fd.piotroski_rating }})</span></b></span>
                  <span *ngIf="fd.debtor_days"><b>⏱️ Debtor Days:</b> <b [style.color]="fd.debtor_days > 120 ? '#f87171' : '#38bdf8'">{{ fd.debtor_days }}d</b></span>
                </div>
                <div class="stat-row-split" *ngIf="fd.cash_conversion">
                  <span><b>💰 CFO / PAT:</b> {{ (fd.cash_conversion.cfo_to_pat_ratio * 100).toFixed(0) }}%</span>
                  <span *ngIf="fd.earnings_quality && fd.earnings_quality.distortion_pct > 0"><b>Distortion:</b> <b [style.color]="fd.earnings_quality.distortion_pct > 20 ? '#f87171' : '#f59e0b'">{{ fd.earnings_quality.distortion_pct }}%</b></span>
                </div>
                <!-- Governance Telemetry -->
                <div class="stat-row-split" *ngIf="fd.governance_telemetry">
                  <span><b>🏛️ Governance:</b> <b [style.color]="fd.governance_telemetry.governance_grade === 'SOUND' ? '#34d399' : (fd.governance_telemetry.governance_grade === 'HIGH_RISK' ? '#f87171' : '#f59e0b')">{{ fd.governance_telemetry.governance_grade }}</b></span>
                  <span *ngIf="fd.governance_telemetry.promoter_holding_pct"><b>Promoter:</b> {{ fd.governance_telemetry.promoter_holding_pct }}%</span>
                </div>
                <!-- Peer Benchmarks -->
                <div class="stat-line" *ngIf="fd.peer_benchmarks?.peer_verdict">
                  <span><b>👥 Peer Valuation:</b> <span class="text-sky">{{ fd.peer_benchmarks.peer_verdict }}</span></span>
                </div>
                <div class="forensic-flags" *ngIf="fd.red_flags && fd.red_flags.length > 0">
                  <div class="flag-item" *ngFor="let rf of fd.red_flags">⚠️ {{ rf }}</div>
                </div>
              </div>
            </div>
          </div>

          <!-- 4. Institutional Volume Flow & Structural Swing Levels -->
          <div class="detail-card">
            <div class="detail-card-title text-sky">
              <span>📊</span> Institutional Volume Flow &amp; Structural Swing Levels
            </div>
            <div class="stats-list" *ngIf="techLevels() as t">
              <div class="stat-line">
                <span><b>📊 Inst. Volume (20D U/D):</b> <strong [style.color]="t.udColor">{{ t.udText }}</strong></span>
              </div>
              <div class="stat-line">
                <span><b>🎯 20D Swing Levels:</b> <code class="mono-code text-light">{{ t.swing20 }}</code></span>
              </div>
              <div class="stat-line">
                <span><b>📈 60D Quarterly Range:</b> <code class="mono-code text-light">{{ t.swing60 }}</code></span>
              </div>
              <div class="stat-line">
                <span><b>🏆 52-Week High / Low:</b> <code class="mono-code text-light">{{ t.range52 }}</code></span>
              </div>
            </div>
          </div>

        </div>

        <!-- Verified Corporate Business Activity Digest -->
        <div class="detail-card news-card" *ngIf="newsDigest()">
          <div class="detail-card-title text-sky">
            <span>📰</span> Verified Corporate Business Activity &amp; Operations Digest
          </div>
          <p class="news-text">{{ newsDigest() }}</p>
        </div>

        <!-- Long-Term Wealth Compounder & Moat Analysis (1-3 Years) -->
        <div class="detail-card lt-card">
          <div class="detail-card-title text-green">
            <span>🏛️</span> Long-Term Wealth &amp; Compounder Horizon (1–3 Years)
          </div>
          <div class="lt-body" *ngIf="ltSignal() as lt">
            <div class="lt-row-split">
              <div>
                <b>Long-Term Rating:</b>
                <span class="lt-rating-label" [class.highlight-green]="lt.is_top_wealth_pick">
                  {{ lt.long_term_verdict || 'Accumulate on Dips' }}
                </span>
              </div>
              <div class="lt-target-pill">
                <b>3Y Target:</b> <strong class="text-white">{{ lt.long_term_target || 'N/A' }}</strong>
                <span class="bold" *ngIf="lt.long_term_upside_pct" [class.text-green]="!lt.long_term_upside_pct.startsWith('-')" [class.text-red]="lt.long_term_upside_pct.startsWith('-')">({{ lt.long_term_upside_pct }})</span>
              </div>
            </div>

            <div class="stat-line">
              <b>Economic Moat:</b> <span class="text-light">{{ lt.long_term_moat || 'Industry Standard' }}</span>
            </div>

            <div class="stat-line" *ngIf="lt.long_term_thesis">
              <b>Multi-Year Thesis:</b> <span class="text-light">{{ lt.long_term_thesis }}</span>
            </div>

            <div class="lt-peers-row" *ngIf="lt.suggested_long_term_peers && lt.suggested_long_term_peers.length > 0">
              <span class="peers-label">Recommended Long-Term Sector Peers:</span>
              <button class="peer-btn" *ngFor="let p of lt.suggested_long_term_peers" (click)="openPeer(p)">
                {{ p }} ↗
              </button>
            </div>
          </div>
        </div>

        <!-- Financial Statements Deep-Dive (Income, Balance, Cashflow) -->
        <div class="detail-card financials-tab-card" *ngIf="companyProfile() as cp">
          <div class="detail-card-title text-amber" style="justify-content: space-between;">
            <div style="display: flex; align-items: center; gap: 6px;">
              <span>📑</span> Audited Financial Statements &amp; Quality Metrics
            </div>
            <div class="fin-tabs">
              <button class="fin-tab-btn" [class.active]="activeFinTab() === 'income'" (click)="activeFinTab.set('income')">Income</button>
              <button class="fin-tab-btn" [class.active]="activeFinTab() === 'balance'" (click)="activeFinTab.set('balance')">Balance Sheet</button>
              <button class="fin-tab-btn" [class.active]="activeFinTab() === 'cashflow'" (click)="activeFinTab.set('cashflow')">Cash Flow</button>
            </div>
          </div>

          <!-- Income Tab -->
          <div class="fin-tab-content" *ngIf="activeFinTab() === 'income'">
            <div class="stat-row-split" *ngIf="cp.earningsQuality; else incomeUnavailable">
              <span><b>Reported PAT:</b> Rs. {{ cp.earningsQuality.reportedPAT }} Cr</span>
              <span><b>Adjusted PAT:</b> Rs. {{ cp.earningsQuality.adjustedPAT }} Cr</span>
              <span><b>Sustainable PAT:</b> <strong class="text-green">Rs. {{ cp.earningsQuality.sustainablePAT }} Cr</strong></span>
            </div>
            <ng-template #incomeUnavailable>
              <div class="stat-line" style="color: #94a3b8;">Income statement earnings quality telemetry unavailable for this ticker.</div>
            </ng-template>
            <div class="stat-line" style="margin-top: 6px;" *ngIf="cp.governanceGrade">
              <span><b>Governance Status:</b> <strong [style.color]="cp.governanceGrade === 'SOUND' ? '#34d399' : (cp.governanceGrade === 'UNAUDITED' ? '#94a3b8' : '#f87171')">{{ cp.governanceGrade }}</strong></span>
              <span *ngIf="cp.promoterHoldingPct != null" style="margin-left: 12px;"><b>Promoter Stake:</b> {{ cp.promoterHoldingPct }}%</span>
              <span *ngIf="cp.promoterPledgePct != null" style="margin-left: 12px;"><b>Pledged:</b> {{ cp.promoterPledgePct }}%</span>
            </div>
          </div>

          <!-- Balance Sheet Tab -->
          <div class="fin-tab-content" *ngIf="activeFinTab() === 'balance'">
            <ng-container *ngIf="cp.forensicAnalysis?.solvency_health as solv; else balanceUnavailable">
              <div class="stat-row-split" *ngIf="solv.total_debt != null && solv.total_cash != null && solv.net_debt != null; else balanceUnavailable">
                <span><b>Total Debt:</b> Rs. {{ solv.total_debt }} Cr</span>
                <span><b>Total Cash:</b> Rs. {{ solv.total_cash }} Cr</span>
                <span><b>Net Debt:</b> <strong [style.color]="solv.net_debt <= 0 ? '#34d399' : '#f87171'">Rs. {{ solv.net_debt }} Cr</strong></span>
              </div>
              <div class="stat-line" style="margin-top: 6px;">
                <span><b>Solvency Rating:</b> <span class="text-sky">{{ solv.solvency_rating || 'UNAUDITED' }}</span></span>
                <span *ngIf="solv.estimated_interest_coverage != null" style="margin-left: 12px;"><b>Interest Coverage:</b> {{ solv.estimated_interest_coverage }}x</span>
              </div>
            </ng-container>
            <ng-template #balanceUnavailable>
              <div class="stat-line" style="color: #94a3b8;">Balance sheet solvency statements unavailable for this ticker.</div>
            </ng-template>
          </div>

          <!-- Cash Flow Tab -->
          <div class="fin-tab-content" *ngIf="activeFinTab() === 'cashflow'">
            <ng-container *ngIf="cp.forensicAnalysis?.cash_conversion as cf; else cfUnavailable">
              <div class="stat-row-split" *ngIf="cf.cfo != null && cf.capex != null && cf.fcf != null; else cfUnavailable">
                <span><b>CFO:</b> Rs. {{ cf.cfo }} Cr</span>
                <span><b>Capex:</b> Rs. {{ cf.capex }} Cr</span>
                <span><b>Free Cash Flow:</b> <strong class="text-green">Rs. {{ cf.fcf }} Cr</strong></span>
              </div>
              <div class="stat-line" style="margin-top: 6px;">
                <span *ngIf="cf.cfo_to_pat_ratio != null"><b>CFO / PAT Conversion:</b> <strong [style.color]="cf.cfo_to_pat_ratio >= 0.8 ? '#34d399' : '#f87171'">{{ (cf.cfo_to_pat_ratio * 100).toFixed(0) }}%</strong></span>
                <span [style.margin-left]="cf.cfo_to_pat_ratio != null ? '12px' : '0'"><b>Conversion Status:</b> {{ cf.conversion_status || 'UNAUDITED' }}</span>
              </div>
            </ng-container>
            <ng-template #cfUnavailable>
              <div class="stat-line" style="color: #94a3b8;">Cash flow conversion statements unavailable for this ticker.</div>
            </ng-template>
          </div>
        </div>

        <!-- Master Synthesizer AI Report (Markdown) -->
        <div class="synthesizer-report-box" *ngIf="s.synth_output?.final_report">
          <div [innerHTML]="parsedReport()"></div>
        </div>

        <!-- Recommendation History (Bottom of Detail View) -->
        <div class="detail-card rec-history-card">
          <div class="rec-history-head">
            <div class="detail-card-title text-sky">
              <span>🗓️</span> Recommendation History ({{ s.symbol }})
            </div>
            <div class="rec-history-controls">
              <div class="tab-group" title="Recommendation History Window">
                <button class="tab-btn" [class.active]="recHistoryDays() === 30" (click)="changeRecHistoryDays(30)">30D</button>
                <button class="tab-btn" [class.active]="recHistoryDays() === 60" (click)="changeRecHistoryDays(60)">60D</button>
                <button class="tab-btn" [class.active]="recHistoryDays() === 90" (click)="changeRecHistoryDays(90)">90D</button>
                <button class="tab-btn" [class.active]="recHistoryDays() === 180" (click)="changeRecHistoryDays(180)">180D</button>
                <button class="tab-btn" [class.active]="recHistoryDays() === 365" (click)="changeRecHistoryDays(365)">1Y</button>
              </div>
              <button class="tab-btn" (click)="loadRecommendationHistory(s.symbol)" [disabled]="isLoadingRecHistory()">
                {{ isLoadingRecHistory() ? 'Loading…' : '↻ Refresh' }}
              </button>
            </div>
          </div>

          <div class="rec-summary-strip" *ngIf="recHistorySummary() as sum">
            <span class="rec-sum-pill">Calls <b>{{ sum.calls }}</b></span>
            <span class="rec-sum-pill pill-g">Right <b>{{ sum.green }}</b></span>
            <span class="rec-sum-pill pill-r">Wrong <b>{{ sum.red }}</b></span>
            <span class="rec-sum-pill">Pending <b>{{ sum.pending }}</b></span>
            <span class="rec-sum-pill pill-acc" *ngIf="recHitRate() !== '—'">Hit Rate <b>{{ recHitRate() }}</b></span>
          </div>

          <div class="stox-filter-bar" *ngIf="!isLoadingRecHistory() && !recHistoryError() && recHistoryEntries().length > 0">
            <div class="stox-filter-pills" role="group" aria-label="Recommendation verdict filter">
              <button type="button" class="stox-filter-pill" [class.active]="recVerdictFilter() === 'ALL'" (click)="recVerdictFilter.set('ALL')">All</button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="recVerdictFilter() === 'BUY'" (click)="recVerdictFilter.set('BUY')">BUY</button>
              <button type="button" class="stox-filter-pill pill-acc" [class.active]="recVerdictFilter() === 'ACCUMULATE'" (click)="recVerdictFilter.set('ACCUMULATE')">ACCUMULATE</button>
              <button type="button" class="stox-filter-pill pill-hold" [class.active]="recVerdictFilter() === 'HOLD'" (click)="recVerdictFilter.set('HOLD')">HOLD</button>
              <button type="button" class="stox-filter-pill pill-sell" [class.active]="recVerdictFilter() === 'SELL'" (click)="recVerdictFilter.set('SELL')">SELL</button>
            </div>
            <div class="stox-filter-pills" role="group" aria-label="Recommendation outcome filter">
              <button type="button" class="stox-filter-pill" [class.active]="recResultFilter() === 'ALL'" (click)="recResultFilter.set('ALL')">Any Outcome</button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="recResultFilter() === 'green'" (click)="recResultFilter.set('green')">Right</button>
              <button type="button" class="stox-filter-pill pill-sell" [class.active]="recResultFilter() === 'red'" (click)="recResultFilter.set('red')">Wrong</button>
              <button type="button" class="stox-filter-pill pill-hold" [class.active]="recResultFilter() === 'pending'" (click)="recResultFilter.set('pending')">Pending</button>
            </div>
            <button
              type="button"
              class="stox-filter-reset"
              *ngIf="recVerdictFilter() !== 'ALL' || recResultFilter() !== 'ALL'"
              (click)="resetRecFilters()"
            >
              Reset
            </button>
          </div>

          <div class="rec-status-msg" *ngIf="isLoadingRecHistory()">⏳ Loading recommendation history...</div>
          <div class="rec-status-msg rec-err" *ngIf="!isLoadingRecHistory() && recHistoryError()">{{ recHistoryError() }}</div>

          <app-stox-grid
            *ngIf="!isLoadingRecHistory() && !recHistoryError()"
            [data]="filteredRecHistoryEntries()"
            [columns]="recHistoryColumns"
            [maxVisibleRows]="8"
            [rowHeightPx]="54"
            [emptyText]="'No past recommendations match your filters in the selected window.'"
          />
        </div>

          </div><!-- /.modal-main-col -->

          <!-- Right Column: Confirmation Scorecard -->
          <aside class="modal-confirm-col" *ngIf="confirmationScorecard() as sc">
            <!-- ML Win Probability & Top-3 Drivers Card (v3.0 — shown when available) -->
            <div class="confirm-card ml-detail-card" *ngIf="mlSignal() as ml">
              <div class="confirm-header">
                <div class="confirm-title">🤖 ML Win Probability</div>
                <span class="ml-prob-pill" [class.ml-high]="ml.prob >= 65" [class.ml-mod]="ml.prob >= 55 && ml.prob < 65">
                  {{ ml.prob | number:'1.1-1' }}% · {{ ml.tierLabel }}
                </span>
              </div>
              <div class="ml-gauge-bar" [title]="'Calibrated OOS win probability: ' + ml.prob + '%'">
                <div class="ml-gauge-fill" [style.width.%]="ml.prob" [class.ml-high]="ml.prob >= 65" [class.ml-mod]="ml.prob >= 55 && ml.prob < 65"></div>
              </div>
              <div class="check-section-label" *ngIf="ml.drivers.length">Top 3 Model Drivers (SHAP)</div>
              <div class="check-list" *ngIf="ml.drivers.length">
                <div class="check-item" *ngFor="let d of ml.drivers" [ngClass]="d.direction === 'bullish' ? 'chk-bullish' : 'chk-bearish'">
                  <div class="chk-left">
                    <span class="chk-dot">{{ d.direction === 'bullish' ? '▲' : '▼' }}</span>
                    <span class="chk-name">{{ d.label }}</span>
                  </div>
                  <span class="chk-detail col-mono">{{ d.impact >= 0 ? '+' : '' }}{{ d.impact | number:'1.3-3' }}</span>
                </div>
              </div>
            </div>

            <div class="confirm-card">
              <div class="confirm-header">
                <div class="confirm-title">🛡️ Confirmation Scorecard</div>
                <span class="confirm-bias-pill" [ngClass]="'bias-' + sc.biasClass">{{ sc.biasLabel }}</span>
              </div>

              <!-- Bullish vs Bearish Tally -->
              <div class="tally-row">
                <div class="tally-box bull">
                  <span class="tally-num">{{ sc.bullCount }}</span>
                  <span class="tally-lbl">Bullish</span>
                </div>
                <div class="tally-box bear">
                  <span class="tally-num">{{ sc.bearCount }}</span>
                  <span class="tally-lbl">Bearish</span>
                </div>
                <div class="tally-box wait">
                  <span class="tally-num">{{ sc.neutralCount }}</span>
                  <span class="tally-lbl">Wait / Neutral</span>
                </div>
              </div>

              <div class="tally-meter" title="Bullish vs Bearish check ratio">
                <div class="tally-meter-bull" [style.width.%]="sc.bullPct"></div>
                <div class="tally-meter-bear" [style.width.%]="sc.bearPct"></div>
              </div>

              <!-- 4 Breakout Entry Conditions -->
              <div class="check-section-label">Breakout Entry Conditions</div>
              <div class="check-list">
                <div class="check-item" *ngFor="let c of sc.breakoutChecks" [ngClass]="'chk-' + c.status">
                  <div class="chk-left">
                    <span class="chk-dot">{{ c.status === 'bullish' ? '▲' : (c.status === 'bearish' ? '▼' : '•') }}</span>
                    <div class="chk-text">
                      <div class="chk-name">{{ c.label }}</div>
                      <div class="chk-detail">{{ c.detail }}</div>
                    </div>
                  </div>
                  <span class="chk-badge" [ngClass]="'badge-' + c.status">
                    {{ c.status === 'bullish' ? 'BULL' : (c.status === 'bearish' ? 'BEAR' : 'WAIT') }}
                  </span>
                </div>
              </div>

              <!-- Technical & Quant Checks -->
              <div class="check-section-label">Technical &amp; Quant Checks</div>
              <div class="check-list">
                <div class="check-item" *ngFor="let c of sc.technicalChecks" [ngClass]="'chk-' + c.status">
                  <div class="chk-left">
                    <span class="chk-dot">{{ c.status === 'bullish' ? '▲' : (c.status === 'bearish' ? '▼' : '•') }}</span>
                    <div class="chk-text">
                      <div class="chk-name">{{ c.label }}</div>
                      <div class="chk-detail">{{ c.detail }}</div>
                    </div>
                  </div>
                  <span class="chk-badge" [ngClass]="'badge-' + c.status">
                    {{ c.status === 'bullish' ? 'BULL' : (c.status === 'bearish' ? 'BEAR' : 'NEUT') }}
                  </span>
                </div>
              </div>

              <!-- Synthesizer Evidence Signals (when available) -->
              <ng-container *ngIf="sc.evidenceChecks.length > 0">
                <div class="check-section-label">Multi-Agent Evidence</div>
                <div class="check-list">
                  <div class="check-item" *ngFor="let c of sc.evidenceChecks" [ngClass]="'chk-' + c.status">
                    <div class="chk-left">
                      <span class="chk-dot">{{ c.status === 'bullish' ? '▲' : (c.status === 'bearish' ? '▼' : '•') }}</span>
                      <div class="chk-text">
                        <div class="chk-name">{{ c.label }}</div>
                        <div class="chk-detail">{{ c.detail }}</div>
                      </div>
                    </div>
                    <span class="chk-badge" [ngClass]="'badge-' + c.status">
                      {{ c.status === 'bullish' ? 'BULL' : (c.status === 'bearish' ? 'BEAR' : 'NEUT') }}
                    </span>
                  </div>
                </div>
              </ng-container>
            </div>
          </aside>
        </div><!-- /.modal-two-col -->

      </div>
    </div>
  `,
  styles: [`
    .modal-overlay {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.85);
      backdrop-filter: blur(10px);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 2000;
      padding: 12px 16px;
    }

    .btn-fs { background: rgba(148, 163, 184, 0.16) !important; border: 1px solid rgba(148, 163, 184, 0.3) !important; }
    .modal-overlay.is-full { padding: 0; align-items: stretch; }
    .modal-overlay.is-full .modal-card {
      width: 100vw; max-width: none; height: 100vh; max-height: none;
      border-radius: 0; border: none; padding: 18px 28px 32px;
    }
    .chart-mode-flat { flex-wrap: wrap; }

    .modal-overlay.standalone-page {
      position: static;
      inset: auto;
      background: #070d1a;
      backdrop-filter: none;
      display: block;
      z-index: auto;
      padding: 0;
      min-height: 100vh;
    }

    .modal-overlay.standalone-page .modal-card {
      width: 100%;
      max-width: none;
      max-height: none;
      overflow-y: visible;
      margin: 0 auto;
      background: transparent;
      border-radius: 0;
      border: none;
      box-shadow: none;
      padding: 20px 28px 48px;
      box-sizing: border-box;
      gap: 20px;
    }

    /* Full-Page Hero Header */
    .detail-hero-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: 16px;
      padding: 18px 22px;
      background: linear-gradient(135deg, rgba(15, 23, 42, 0.95), rgba(30, 41, 59, 0.72));
      border: 1px solid rgba(148, 163, 184, 0.16);
      border-radius: 16px;
    }
    .hero-left {
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-width: 0;
      flex: 1 1 420px;
    }
    .hero-top-meta {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .hero-back-btn {
      background: rgba(148, 163, 184, 0.12);
      border: 1px solid rgba(148, 163, 184, 0.24);
      color: #cbd5e1;
      padding: 4px 11px;
      border-radius: 8px;
      font-size: 0.76rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .hero-back-btn:hover {
      background: rgba(56, 189, 248, 0.18);
      border-color: rgba(56, 189, 248, 0.45);
      color: #f8fafc;
    }
    .hero-exchange-chip,
    .hero-sector-chip,
    .hero-industry-chip {
      font-size: 0.72rem;
      font-weight: 600;
      padding: 3px 9px;
      border-radius: 999px;
    }
    .hero-exchange-chip {
      background: rgba(99, 102, 241, 0.18);
      color: #a5b4fc;
      border: 1px solid rgba(99, 102, 241, 0.35);
    }
    .hero-sector-chip {
      background: rgba(56, 189, 248, 0.14);
      color: #7dd3fc;
      border: 1px solid rgba(56, 189, 248, 0.28);
    }
    .hero-industry-chip {
      background: rgba(148, 163, 184, 0.12);
      color: #cbd5e1;
      border: 1px solid rgba(148, 163, 184, 0.2);
    }
    .hero-title-row {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }
    .hero-symbol-badge {
      font-family: 'JetBrains Mono', monospace;
      font-size: 1.05rem;
      font-weight: 800;
      letter-spacing: 0.04em;
      padding: 5px 12px;
      border-radius: 10px;
      background: linear-gradient(135deg, rgba(14, 165, 233, 0.24), rgba(99, 102, 241, 0.24));
      border: 1px solid rgba(56, 189, 248, 0.45);
      color: #e0f2fe;
    }
    .hero-company-name {
      font-family: 'Outfit', sans-serif;
      font-size: 1.55rem;
      font-weight: 700;
      color: #f8fafc;
      margin: 0;
      line-height: 1.2;
    }
    .hero-price-row {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      margin-top: 2px;
    }
    .hero-price-val {
      font-size: 1.3rem;
      font-weight: 700;
      color: #f8fafc;
    }
    .hero-chg-pill {
      font-size: 0.82rem;
      font-weight: 700;
      padding: 3px 9px;
      border-radius: 6px;
    }
    .hero-chg-pill.chg-up { background: rgba(16, 185, 129, 0.18); color: #34d399; }
    .hero-chg-pill.chg-down { background: rgba(239, 68, 68, 0.18); color: #f87171; }
    .hero-mcap-inline {
      font-size: 0.82rem;
      color: #94a3b8;
    }
    .hero-mcap-inline b { color: #e2e8f0; }
    .hero-actions-right {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }

    /* Company Overview & Competitive Intelligence Card */
    .company-profile-card {
      background: rgba(15, 23, 42, 0.82);
      border: 1px solid rgba(148, 163, 184, 0.16);
      border-radius: 14px;
      padding: 18px 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .cp-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .cp-title-group {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .cp-icon { font-size: 1.05rem; }
    .cp-heading {
      font-family: 'Outfit', sans-serif;
      font-size: 1rem;
      font-weight: 700;
      color: #e2e8f0;
      margin: 0;
    }
    .cp-updated-badge {
      font-size: 0.72rem;
      color: #94a3b8;
      background: rgba(148, 163, 184, 0.1);
      padding: 3px 9px;
      border-radius: 999px;
    }
    .cp-about-block {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .cp-about-text {
      margin: 0;
      font-size: 0.86rem;
      line-height: 1.6;
      color: #cbd5e1;
    }
    .cp-about-clamped {
      display: -webkit-box;
      -webkit-line-clamp: 3;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .cp-read-more {
      align-self: flex-start;
      background: none;
      border: none;
      color: #38bdf8;
      font-size: 0.78rem;
      font-weight: 600;
      cursor: pointer;
      padding: 0;
    }
    .cp-read-more:hover { text-decoration: underline; }
    .cp-facts-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
      gap: 10px;
    }
    .cp-fact-item {
      background: rgba(30, 41, 59, 0.55);
      border: 1px solid rgba(148, 163, 184, 0.12);
      border-radius: 10px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .cp-fact-label {
      font-size: 0.7rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: #94a3b8;
      font-weight: 600;
    }
    .cp-fact-value {
      font-size: 0.84rem;
      font-weight: 600;
      color: #f1f5f9;
      word-break: break-word;
    }
    .cp-fact-highlight {
      color: #38bdf8;
    }
    .cp-fact-link {
      font-size: 0.82rem;
      font-weight: 600;
      color: #38bdf8;
      text-decoration: none;
      word-break: break-all;
    }
    .cp-fact-link:hover { text-decoration: underline; }
    .cp-competitors-row {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      padding-top: 6px;
      border-top: 1px solid rgba(148, 163, 184, 0.12);
    }
    .cp-comp-label {
      font-size: 0.78rem;
      font-weight: 700;
      color: #94a3b8;
      margin-right: 4px;
    }
    .cp-comp-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .cp-comp-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      background: rgba(30, 41, 59, 0.8);
      border: 1px solid rgba(56, 189, 248, 0.25);
      color: #e2e8f0;
      padding: 5px 10px;
      border-radius: 8px;
      font-size: 0.78rem;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .cp-comp-chip:hover {
      background: rgba(56, 189, 248, 0.18);
      border-color: rgba(56, 189, 248, 0.6);
      transform: translateY(-1px);
    }
    .cp-comp-sym {
      font-family: 'JetBrains Mono', monospace;
      font-weight: 700;
      color: #7dd3fc;
    }
    .cp-comp-name {
      color: #cbd5e1;
      max-width: 160px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    :host-context([data-theme='light']) .modal-overlay.standalone-page {
      background: #f1f5f9 !important;
    }
    :host-context([data-theme='light']) .detail-hero-header,
    :host-context([data-theme='light']) .company-profile-card,
    :host-context([data-theme='light']) .ps-card,
    :host-context([data-theme='light']) .forensic-box,
    :host-context([data-theme='light']) .detail-card.financials-tab-card,
    :host-context([data-theme='light']) .synthesizer-report-box {
      background: #ffffff !important;
      border-color: #cbd5e1 !important;
      color: #0f172a;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
    }
    :host-context([data-theme='light']) .tv-chart-shell {
      background: #ffffff !important;
      border-color: #cbd5e1 !important;
    }
    :host-context([data-theme='light']) .ps-card input,
    :host-context([data-theme='light']) .ps-input-group input {
      background: #f8fafc !important;
      border-color: #cbd5e1 !important;
      color: #0f172a !important;
    }
    :host-context([data-theme='light']) .hero-company-name,
    :host-context([data-theme='light']) .hero-price-val,
    :host-context([data-theme='light']) .hero-mcap-inline b,
    :host-context([data-theme='light']) .cp-heading,
    :host-context([data-theme='light']) .cp-fact-value,
    :host-context([data-theme='light']) .ps-title,
    :host-context([data-theme='light']) .ps-val,
    :host-context([data-theme='light']) .forensic-title,
    :host-context([data-theme='light']) .synthesizer-report-box h1,
    :host-context([data-theme='light']) .synthesizer-report-box h2,
    :host-context([data-theme='light']) .synthesizer-report-box h3,
    :host-context([data-theme='light']) .synthesizer-report-box strong {
      color: #0f172a !important;
    }
    :host-context([data-theme='light']) .cp-about-text,
    :host-context([data-theme='light']) .synthesizer-report-box,
    :host-context([data-theme='light']) .synthesizer-report-box p,
    :host-context([data-theme='light']) .synthesizer-report-box li {
      color: #334155 !important;
    }
    :host-context([data-theme='light']) .hero-back-btn {
      background: #f1f5f9 !important;
      border-color: #cbd5e1 !important;
      color: #334155 !important;
    }
    :host-context([data-theme='light']) .hero-exchange-chip {
      background: var(--tone-purple-bg) !important;
      border-color: var(--tone-purple-border) !important;
      color: var(--tone-purple-fg) !important;
    }
    :host-context([data-theme='light']) .hero-sector-chip,
    :host-context([data-theme='light']) .hero-symbol-badge {
      background: var(--tone-info-bg) !important;
      border-color: var(--tone-info-border) !important;
      color: var(--tone-info-fg) !important;
    }
    :host-context([data-theme='light']) .hero-industry-chip {
      background: var(--tone-neutral-bg) !important;
      border-color: var(--tone-neutral-border) !important;
      color: var(--tone-neutral-fg) !important;
    }
    :host-context([data-theme='light']) .hero-chg-pill.chg-up {
      background: var(--tone-success-bg) !important;
      color: var(--tone-success-fg) !important;
    }
    :host-context([data-theme='light']) .hero-chg-pill.chg-down {
      background: var(--tone-danger-bg) !important;
      color: var(--tone-danger-fg) !important;
    }
    :host-context([data-theme='light']) .btn-reanalyze {
      background: #0284c7 !important;
      border-color: #0369a1 !important;
      color: #ffffff !important;
    }
    :host-context([data-theme='light']) .hero-mcap-inline,
    :host-context([data-theme='light']) .cp-updated-badge,
    :host-context([data-theme='light']) .cp-fact-label,
    :host-context([data-theme='light']) .cp-comp-label,
    :host-context([data-theme='light']) .legend-item,
    :host-context([data-theme='light']) .ps-label,
    :host-context([data-theme='light']) .ps-note {
      color: #475569 !important;
    }
    :host-context([data-theme='light']) .cp-read-more,
    :host-context([data-theme='light']) .cp-fact-link {
      color: #0369a1 !important;
    }
    :host-context([data-theme='light']) .tab-btn,
    :host-context([data-theme='light']) .fin-tab-btn {
      background: #f1f5f9 !important;
      border-color: #cbd5e1 !important;
      color: #334155 !important;
    }
    :host-context([data-theme='light']) .tab-btn.active,
    :host-context([data-theme='light']) .fin-tab-btn.active {
      background: #0284c7 !important;
      border-color: #0369a1 !important;
      color: #ffffff !important;
    }
    .duration-return-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 3px 10px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      white-space: nowrap;
      border: 1px solid transparent;
    }
    .duration-return-pill.ret-up {
      background: var(--tone-success-bg, rgba(110, 196, 167, 0.12));
      color: var(--tone-success-fg, #6ec4a7);
      border-color: var(--tone-success-border, rgba(110, 196, 167, 0.25));
    }
    .duration-return-pill.ret-down {
      background: var(--tone-danger-bg, rgba(217, 138, 140, 0.12));
      color: var(--tone-danger-fg, #d98a8c);
      border-color: var(--tone-danger-border, rgba(217, 138, 140, 0.25));
    }
    .duration-return-pill .dr-label { opacity: 0.85; font-weight: 500; }
    .duration-return-pill .dr-abs { opacity: 0.85; font-size: 0.69rem; }
    :host-context([data-theme='light']) .cp-fact-item {
      background: #f8fafc;
      border-color: #e2e8f0;
    }
    :host-context([data-theme='light']) .cp-comp-chip {
      background: #f8fafc;
      border-color: #cbd5e1;
      color: #0f172a;
    }
    :host-context([data-theme='light']) .cp-comp-sym {
      color: #0284c7;
    }
    :host-context([data-theme='light']) .cp-comp-name {
      color: #475569;
    }

    .modal-card {
      background: #0f172a;
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 18px;
      width: 100%;
      max-width: none;
      max-height: 96vh;
      overflow-y: auto;
      padding: 24px 28px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.85);
      position: relative;
      display: flex;
      flex-direction: column;
      gap: 16px;
    }

    .modal-two-col {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 400px;
      gap: 18px;
      align-items: start;
    }
    .modal-main-col {
      display: flex;
      flex-direction: column;
      gap: 16px;
      min-width: 0;
    }
    .modal-confirm-col {
      position: sticky;
      top: 0;
    }
    @media (max-width: 1120px) {
      .modal-two-col {
        grid-template-columns: 1fr;
      }
      .modal-confirm-col {
        position: static;
      }
    }

    .modal-card::-webkit-scrollbar { width: 6px; }
    .modal-card::-webkit-scrollbar-thumb { background: rgba(255, 255, 255, 0.15); border-radius: 4px; }

    .stale-data-banner {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 10px 16px;
      margin: 0 20px 14px;
      border-radius: 10px;
      background: rgba(245, 158, 11, 0.14);
      border: 1.5px solid #f59e0b;
      color: #fde68a;
      font-size: 0.82rem;
    }
    .stale-reanalyze-btn {
      background: rgba(245, 158, 11, 0.22);
      border: 1px solid #f59e0b;
      color: #fef3c7;
      border-radius: 7px;
      padding: 4px 10px;
      font-size: 0.76rem;
      font-weight: 700;
      cursor: pointer;
      white-space: nowrap;
    }
    .stale-reanalyze-btn:hover:not(:disabled) { background: rgba(245, 158, 11, 0.35); }
    :host-context([data-theme='light']) .stale-data-banner { background: #fffbeb; color: #92400e; }
    :host-context([data-theme='light']) .stale-reanalyze-btn { background: #fef3c7; color: #92400e; }

    .modal-header-row {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      flex-wrap: wrap;
      gap: 14px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      padding-bottom: 12px;
    }

    .modal-symbol-title {
      font-family: 'Outfit', sans-serif;
      font-size: 1.6rem;
      font-weight: 700;
      color: #fff;
      margin: 0 0 4px 0;
    }

    .modal-sector-sub {
      color: #94a3b8;
      font-size: 0.85rem;
      margin: 0;
    }

    .modal-actions-right {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .verdict-pill {
      font-size: 0.76rem;
      font-weight: 700;
      padding: 6px 14px;
      border-radius: 8px;
      letter-spacing: 0.5px;
      text-transform: uppercase;
    }
    .verdict-pill.verdict-buy { background: rgba(16, 185, 129, 0.2); border: 1px solid #10b981; color: #34d399; }
    .verdict-pill.verdict-accumulate { background: rgba(56, 189, 248, 0.2); border: 1px solid #38bdf8; color: #7dd3fc; }
    .verdict-pill.verdict-hold { background: rgba(245, 158, 11, 0.2); border: 1px solid #f59e0b; color: #fbbf24; }
    .verdict-pill.verdict-sell { background: rgba(239, 68, 68, 0.2); border: 1px solid #ef4444; color: #f87171; }

    .btn-reanalyze {
      background: linear-gradient(135deg, #0284c7, #6366f1);
      border: none;
      color: #fff;
      padding: 7px 16px;
      border-radius: 8px;
      font-size: 0.8rem;
      font-weight: 700;
      cursor: pointer;
      box-shadow: 0 2px 10px rgba(2, 132, 199, 0.3);
      transition: all 0.2s;
    }
    .btn-reanalyze:hover:not(:disabled) { transform: translateY(-1px); opacity: 0.95; }
    .btn-reanalyze:disabled { opacity: 0.6; cursor: not-allowed; }

    .modal-close-icon {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid rgba(255, 255, 255, 0.12);
      color: #94a3b8;
      font-size: 1.1rem;
      border-radius: 8px;
      width: 32px;
      height: 32px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: all 0.2s;
    }
    .modal-close-icon:hover { color: #fff; background: rgba(239, 68, 68, 0.2); border-color: #ef4444; }

    /* Modal Chart Box */
    .modal-chart-box {
      background: rgba(0, 0, 0, 0.4);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 14px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .chart-controls {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }

    .chart-legend {
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 0.72rem;
      color: #94a3b8;
      align-items: center;
    }

    .legend-item { display: inline-flex; align-items: center; gap: 5px; }
    .legend-color { width: 12px; height: 3px; border-radius: 2px; }
    .legend-dash { width: 14px; height: 0; border-top: 2px dashed #38bdf8; }
    .trig-color { border-top-color: #38bdf8; }
    .proj-color { border-top-color: #34d399; }
    .sl-color { border-top-color: #ef4444; }
    .bb-color { background: #38bdf8; }
    .sma-color { background: #f59e0b; }
    .ema5-color { background: #22d3ee; }
    .ema13-color { background: #facc15; }
    .ema26-color { background: #f43f5e; }
    .bull-color { background: #10b981; }
    .bear-color { background: #ef4444; }
    .vol-color { background: rgba(16, 185, 129, 0.7); }

    .ema-toggle.active {
      background: rgba(168, 85, 247, 0.2);
      border-color: #a855f7;
      color: #e9d5ff;
    }
    .vol-toggle.active {
      background: rgba(56, 189, 248, 0.18);
      border-color: #38bdf8;
      color: #7dd3fc;
    }
    .chart-ema-strip {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      font-size: 0.71rem;
      padding: 4px 10px;
      border-radius: 7px;
      background: rgba(15, 23, 42, 0.55);
      border: 1px solid rgba(255, 255, 255, 0.06);
    }
    .ema-align-pill {
      padding: 2px 8px;
      border-radius: 999px;
      font-weight: 700;
      font-size: 0.68rem;
    }
    .ema-align-bullish { background: rgba(16, 185, 129, 0.16); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.35); }
    .ema-align-bearish { background: rgba(239, 68, 68, 0.16); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.35); }
    .ema-align-mixed { background: rgba(148, 163, 184, 0.14); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.3); }
    .ema-val-chip {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      color: #94a3b8;
      font-family: 'JetBrains Mono', monospace;
    }
    .ema-val-chip b { color: #e2e8f0; }
    .ema-dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; }
    .ema-cross-pill {
      margin-left: auto;
      padding: 2px 8px;
      border-radius: 999px;
      font-weight: 700;
      font-size: 0.68rem;
    }
    .ema-cross-pill.cross-bullish { background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.4); }
    .ema-cross-pill.cross-bearish { background: rgba(239, 68, 68, 0.18); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.4); }

    .chart-time-tabs { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .chart-mode-bar { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; width: 100%; justify-content: space-between; }
    .chart-mode-group { position: relative; }
    .more-charts-wrap { position: relative; display: inline-flex; }
    .more-charts-btn .caret { font-size: 0.7rem; margin-left: 3px; opacity: 0.85; }
    .more-charts-menu {
      position: absolute; top: calc(100% + 6px); left: 0; z-index: 60;
      min-width: 175px; padding: 6px; border-radius: 10px;
      background: #0f172a; border: 1px solid rgba(56, 189, 248, 0.35);
      box-shadow: 0 12px 28px rgba(0, 0, 0, 0.55);
      display: flex; flex-direction: column; gap: 2px;
    }
    .more-charts-item {
      text-align: left; padding: 7px 10px; border-radius: 7px; border: none;
      background: transparent; color: #e2e8f0; font-size: 0.78rem; font-weight: 500;
      cursor: pointer; transition: background 0.12s ease, color 0.12s ease;
    }
    .more-charts-item:hover { background: rgba(56, 189, 248, 0.16); color: #38bdf8; }
    .more-charts-item.active { background: rgba(56, 189, 248, 0.24); color: #7dd3fc; font-weight: 700; }
    .sales-bar-color { background: #6366f1; }
    .val-line-color { background: #38bdf8; }
    .text-amber { color: #fbbf24; }
    :host-context([data-theme='light']) .more-charts-menu {
      background: #ffffff; border-color: rgba(15, 23, 42, 0.16);
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.14);
    }
    :host-context([data-theme='light']) .more-charts-item { color: #0f172a; }
    :host-context([data-theme='light']) .more-charts-item:hover { background: rgba(2, 132, 199, 0.1); color: #0284c7; }
    :host-context([data-theme='light']) .more-charts-item.active { background: rgba(2, 132, 199, 0.16); color: #0369a1; }
    .tab-group { display: inline-flex; gap: 4px; align-items: center; }
    .tick-group {
      padding-left: 8px;
      border-left: 1px solid rgba(255, 255, 255, 0.1);
    }
    .tick-label {
      font-size: 0.7rem;
      color: #94a3b8;
      font-weight: 600;
      margin-right: 2px;
    }
    .chart-note-bar {
      font-size: 0.72rem;
      color: #fbbf24;
      background: rgba(245, 158, 11, 0.1);
      border: 1px solid rgba(245, 158, 11, 0.25);
      border-radius: 6px;
      padding: 4px 10px;
    }
    .tab-btn {
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.1);
      color: #94a3b8;
      padding: 4px 10px;
      border-radius: 6px;
      font-size: 0.72rem;
      font-weight: 600;
      cursor: pointer;
    }
    .tab-btn.active, .tab-btn:hover {
      background: rgba(56, 189, 248, 0.2);
      border-color: #38bdf8;
      color: #fff;
    }
    .proj-toggle.active {
      background: rgba(16, 185, 129, 0.18);
      border-color: #10b981;
      color: #6ee7b7;
    }

    .chart-proj-banner {
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding: 7px 11px;
      border-radius: 8px;
      background: rgba(16, 185, 129, 0.08);
      border: 1px solid rgba(16, 185, 129, 0.25);
      font-size: 0.74rem;
    }
    .chart-proj-banner.bear {
      background: rgba(239, 68, 68, 0.08);
      border-color: rgba(239, 68, 68, 0.25);
    }
    .proj-banner-left {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .proj-banner-tag {
      padding: 1px 7px;
      border-radius: 999px;
      font-size: 0.65rem;
      font-weight: 700;
    }
    .proj-banner-name { color: #e2e8f0; font-size: 0.77rem; }
    .proj-banner-levels { color: #94a3b8; font-family: 'JetBrains Mono', monospace; font-size: 0.71rem; }
    .proj-banner-summary { color: #a7f3d0; font-size: 0.72rem; line-height: 1.35; }
    .chart-proj-banner.bear .proj-banner-summary { color: #fca5a5; }

    .canvas-wrapper {
      position: relative;
      width: 100%;
      height: 410px;
    }

    canvas {
      width: 100%;
      height: 100%;
      display: block;
      cursor: crosshair;
    }

    .chart-loading-overlay {
      position: absolute;
      inset: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      background: rgba(15, 23, 42, 0.75);
      color: #94a3b8;
      font-size: 0.85rem;
    }

    .chart-tooltip-box {
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.72rem;
      color: #94a3b8;
      min-height: 18px;
    }

    /* 4-Quadrant Grid */
    .modal-details-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 14px;
    }

    @media (max-width: 800px) {
      .modal-details-grid { grid-template-columns: 1fr; }
    }

    .detail-card {
      background: rgba(255, 255, 255, 0.025);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 12px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }

    .detail-card-title {
      font-family: 'Outfit', sans-serif;
      font-size: 0.88rem;
      font-weight: 700;
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .patterns-container {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .pattern-item-card {
      background: rgba(0, 0, 0, 0.3);
      padding: 10px 12px;
      border-radius: 8px;
      border-left: 3px solid #38bdf8;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .pattern-item-card.dir-bullish { border-left-color: #10b981; }
    .pattern-item-card.dir-bearish { border-left-color: #ef4444; }

    .pattern-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
    }

    .pattern-title-group {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .pattern-name { color: #38bdf8; font-size: 0.86rem; }
    .score-pill {
      background: rgba(56, 189, 248, 0.15);
      color: #38bdf8;
      padding: 1px 6px;
      border-radius: 8px;
      font-size: 0.68rem;
      font-weight: 600;
    }
    .status-pill {
      background: rgba(255, 255, 255, 0.08);
      color: #cbd5e1;
      padding: 1px 6px;
      border-radius: 8px;
      font-size: 0.68rem;
    }

    .dir-pill {
      font-size: 0.65rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 8px;
    }
    .dir-pill.pill-bullish { background: rgba(16, 185, 129, 0.2); color: #34d399; }
    .dir-pill.pill-bearish { background: rgba(239, 68, 68, 0.2); color: #f87171; }
    .dir-pill.pill-neutral { background: rgba(100, 116, 139, 0.2); color: #94a3b8; }

    .pattern-desc {
      font-size: 0.78rem;
      color: #cbd5e1;
      line-height: 1.4;
      margin: 0;
    }

    .pattern-proj-callout {
      font-size: 0.77rem;
      color: #6ee7b7;
      background: rgba(16, 185, 129, 0.1);
      border-left: 2px solid #10b981;
      padding: 5px 8px;
      border-radius: 4px;
      margin: 0;
      line-height: 1.4;
    }

    .stage-pill-modal {
      padding: 1px 7px;
      border-radius: 999px;
      font-size: 0.65rem;
      font-weight: 700;
    }
    .stage-imminent { background: rgba(245, 158, 11, 0.18); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.4); }
    .stage-forming { background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.35); }
    .stage-fresh { background: rgba(16, 185, 129, 0.16); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.38); }
    .stage-late { background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.35); }
    .stage-neutral { background: rgba(100, 116, 139, 0.16); color: #94a3b8; }

    .pattern-levels {
      display: flex;
      gap: 12px;
      font-size: 0.74rem;
      color: #94a3b8;
      background: rgba(255, 255, 255, 0.03);
      padding: 4px 8px;
      border-radius: 4px;
      flex-wrap: wrap;
    }

    .stats-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
      font-size: 0.8rem;
      line-height: 1.6;
      color: #cbd5e1;
    }

    .stat-line { display: flex; flex-wrap: wrap; gap: 4px; }
    .stat-row-split { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 6px; }

    .forensic-box {
      margin-top: 10px;
      padding: 10px 12px;
      background: rgba(15, 23, 42, 0.7);
      border: 1px solid rgba(245, 158, 11, 0.35);
      border-radius: 8px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .forensic-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.82rem;
    }
    .forensic-title { font-weight: 700; color: #f59e0b; }
    .forensic-verdict-badge { font-weight: 600; font-size: 0.78rem; }
    .forensic-flags {
      margin-top: 4px;
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .flag-item {
      font-size: 0.72rem;
      color: #fca5a5;
      background: rgba(239, 68, 68, 0.12);
      padding: 3px 6px;
      border-radius: 4px;
      border-left: 2px solid #ef4444;
    }

    .mono-code {
      font-family: 'JetBrains Mono', monospace;
      color: #f1f5f9;
    }

    .news-card {
      background: rgba(56, 189, 248, 0.04);
      border-color: rgba(56, 189, 248, 0.2);
    }
    .news-text {
      font-size: 0.82rem;
      color: #e2e8f0;
      line-height: 1.6;
      margin: 0;
    }

    .lt-card {
      background: linear-gradient(135deg, rgba(16, 185, 129, 0.06), rgba(56, 189, 248, 0.04));
      border-color: rgba(16, 185, 129, 0.3);
    }

    .lt-body {
      display: flex;
      flex-direction: column;
      gap: 8px;
      font-size: 0.82rem;
      line-height: 1.6;
      color: #cbd5e1;
    }

    .lt-row-split {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }

    .lt-rating-label { font-weight: 700; color: #cbd5e1; }
    .lt-rating-label.highlight-green { color: #34d399; }

    .lt-target-pill {
      font-family: 'JetBrains Mono', monospace;
      background: rgba(16, 185, 129, 0.18);
      border: 1px solid rgba(16, 185, 129, 0.4);
      padding: 4px 12px;
      border-radius: 8px;
      font-size: 0.78rem;
    }

    .lt-peers-row {
      display: flex;
      align-items: center;
      gap: 8px;
      padding-top: 8px;
      border-top: 1px dashed rgba(255, 255, 255, 0.1);
      flex-wrap: wrap;
    }
    .peers-label { font-size: 0.72rem; color: #94a3b8; font-weight: 600; }

    .peer-btn {
      background: rgba(56, 189, 248, 0.15);
      border: 1px solid rgba(56, 189, 248, 0.3);
      color: #38bdf8;
      padding: 3px 10px;
      border-radius: 6px;
      font-size: 0.74rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.2s;
    }
    .peer-btn:hover { background: #38bdf8; color: #090d16; }

    .financials-tab-card {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(245, 158, 11, 0.35);
    }
    .fin-tabs {
      display: flex;
      gap: 6px;
    }
    .fin-tab-btn {
      background: rgba(30, 41, 59, 0.8);
      border: 1px solid rgba(148, 163, 184, 0.2);
      color: #94a3b8;
      border-radius: 6px;
      padding: 4px 10px;
      font-size: 0.72rem;
      cursor: pointer;
      transition: all 0.2s;
    }
    .fin-tab-btn.active {
      background: rgba(245, 158, 11, 0.2);
      border-color: #f59e0b;
      color: #f59e0b;
      font-weight: 600;
    }
    .fin-tab-content {
      margin-top: 8px;
      font-size: 0.8rem;
    }

    .synthesizer-report-box {
      background: rgba(0, 0, 0, 0.35);
      padding: 20px;
      border-radius: 12px;
      font-size: 0.86rem;
      line-height: 1.6;
      border: 1px solid rgba(255, 255, 255, 0.08);
      color: #e2e8f0;
    }

    /* Colors and helper classes */
    .text-sky { color: #38bdf8; }
    .text-green { color: #10b981; }
    .text-red { color: #ef4444; }
    .text-amber { color: #f59e0b; }
    .text-light { color: #f1f5f9; }
    .text-white { color: #fff; }
    .text-muted { color: #64748b; }
    .bold { font-weight: 700; }
    .empty-text { font-size: 0.8rem; color: #64748b; margin: 0; }

    /* Confirmation Scorecard (Right Column) */
    .confirm-card {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(56, 189, 248, 0.25);
      border-radius: 14px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .confirm-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .confirm-title {
      font-family: 'Outfit', sans-serif;
      font-size: 0.96rem;
      font-weight: 700;
      color: #f8fafc;
    }
    .confirm-bias-pill {
      font-size: 0.68rem;
      font-weight: 700;
      padding: 3px 9px;
      border-radius: 999px;
      text-transform: uppercase;
    }
    .bias-bull { background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.4); }
    .bias-bear { background: rgba(239, 68, 68, 0.18); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.4); }
    .bias-mixed { background: rgba(245, 158, 11, 0.18); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.4); }

    .tally-row {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
    }
    .tally-box {
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 8px;
      padding: 8px 6px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 2px;
    }
    .tally-box.bull { border-color: rgba(16, 185, 129, 0.3); background: rgba(16, 185, 129, 0.08); }
    .tally-box.bear { border-color: rgba(239, 68, 68, 0.3); background: rgba(239, 68, 68, 0.08); }
    .tally-num { font-family: 'JetBrains Mono', monospace; font-size: 1.15rem; font-weight: 800; }
    .tally-box.bull .tally-num { color: #34d399; }
    .tally-box.bear .tally-num { color: #f87171; }
    .tally-box.wait .tally-num { color: #94a3b8; }
    .tally-lbl { font-size: 0.66rem; color: #94a3b8; font-weight: 600; text-transform: uppercase; }

    .tally-meter {
      display: flex;
      height: 6px;
      border-radius: 999px;
      overflow: hidden;
      background: rgba(148, 163, 184, 0.2);
    }
    .tally-meter-bull { background: #10b981; transition: width 0.25s ease; }
    .tally-meter-bear { background: #ef4444; transition: width 0.25s ease; }

    .check-section-label {
      font-size: 0.68rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: #7dd3fc;
      margin-top: 2px;
    }
    .check-list {
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .check-item {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      padding: 7px 10px;
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.025);
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-left: 3px solid #64748b;
    }
    .check-item.chk-bullish { border-left-color: #10b981; }
    .check-item.chk-bearish { border-left-color: #ef4444; }
    .chk-left { display: flex; align-items: flex-start; gap: 7px; min-width: 0; }
    .chk-dot { font-size: 0.7rem; margin-top: 2px; color: #64748b; }
    .chk-bullish .chk-dot { color: #34d399; }
    .chk-bearish .chk-dot { color: #f87171; }
    .chk-text { min-width: 0; }
    .chk-name { font-size: 0.75rem; font-weight: 600; color: #e2e8f0; line-height: 1.25; }
    .chk-detail { font-size: 0.68rem; color: #94a3b8; line-height: 1.3; margin-top: 1px; }
    .chk-badge {
      font-size: 0.62rem;
      font-weight: 700;
      padding: 2px 6px;
      border-radius: 5px;
      flex-shrink: 0;
    }
    .badge-bullish { background: rgba(16, 185, 129, 0.16); color: #34d399; }
    .badge-bearish { background: rgba(239, 68, 68, 0.16); color: #f87171; }
    .badge-neutral { background: rgba(148, 163, 184, 0.15); color: #94a3b8; }

    :host-context([data-theme='light']) .confirm-card {
      background: #f8fafc;
      border-color: #cbd5e1;
    }
    :host-context([data-theme='light']) .confirm-title,
    :host-context([data-theme='light']) .chk-name { color: #0f172a; }
    :host-context([data-theme='light']) .check-item,
    :host-context([data-theme='light']) .tally-box {
      background: #ffffff;
      border-color: #e2e8f0;
    }
    :host-context([data-theme='light']) .check-section-label { color: #0284c7; }
    :host-context([data-theme='light']) .chk-detail,
    :host-context([data-theme='light']) .tally-lbl { color: #475569; }

    /* Recommendation History Card */
    .rec-history-card { gap: 12px; }
    .rec-history-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
    }
    .rec-history-controls {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .rec-summary-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .rec-sum-pill {
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.12);
      color: #cbd5e1;
      padding: 3px 10px;
      border-radius: 8px;
      font-size: 0.73rem;
    }
    .rec-sum-pill.pill-g { color: #34d399; border-color: rgba(52, 211, 153, 0.35); }
    .rec-sum-pill.pill-r { color: #f87171; border-color: rgba(248, 113, 113, 0.35); }
    .rec-sum-pill.pill-acc { color: #7dd3fc; border-color: rgba(56, 189, 248, 0.35); }
    .rec-status-msg { padding: 14px 4px; font-size: 0.8rem; color: #94a3b8; }
    .rec-status-msg.rec-err { color: #f87171; }
    .rec-date { font-size: 0.75rem; color: #cbd5e1; white-space: nowrap; }
    .rec-verdict-cell, .rec-price-cell, .rec-levels-cell, .rec-pattern-cell, .rec-outcome-cell {
      display: flex;
      flex-direction: column;
      gap: 2px;
      font-size: 0.74rem;
    }
    .rec-verdict-cell { flex-direction: row; align-items: center; flex-wrap: wrap; gap: 5px; }
    .rec-conf { font-family: 'JetBrains Mono', monospace; font-size: 0.7rem; color: #94a3b8; }
    .rec-lt-chip {
      font-size: 0.65rem;
      padding: 1px 6px;
      border-radius: 999px;
      background: rgba(167, 139, 250, 0.16);
      color: #c4b5fd;
    }
    .rec-pat-name { font-weight: 600; color: #e2e8f0; }
    .rec-outcome-cell { flex-direction: row; align-items: center; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
    .rec-pending-tag {
      font-size: 0.7rem;
      color: #fbbf24;
      background: rgba(245, 158, 11, 0.14);
      padding: 1px 7px;
      border-radius: 999px;
    }
    .rec-outcome-badge {
      font-size: 0.67rem;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 999px;
      background: rgba(148, 163, 184, 0.15);
      color: #cbd5e1;
    }
    .rec-outcome-badge.res-badge-green { background: rgba(16, 185, 129, 0.18); color: #34d399; }
    .rec-outcome-badge.res-badge-red { background: rgba(239, 68, 68, 0.18); color: #f87171; }
    .rec-outcome-badge.res-badge-pending { background: rgba(245, 158, 11, 0.15); color: #fbbf24; }

    :host-context([data-theme='light']) .chart-ema-strip { background: #f8fafc; border-color: #e2e8f0; }
    :host-context([data-theme='light']) .ema-val-chip b,
    :host-context([data-theme='light']) .rec-pat-name,
    :host-context([data-theme='light']) .rec-date { color: #0f172a; }
    :host-context([data-theme='light']) .rec-sum-pill { background: #f1f5f9; border-color: #cbd5e1; color: #1e293b; }

    /* Detail Trigger-Crossed Banner */
    .detail-trigger-banner {
      display: flex;
      flex-direction: column;
      gap: 6px;
      padding: 10px 14px;
      border-radius: 12px;
      background: rgba(16, 185, 129, 0.1);
      border: 1px solid rgba(16, 185, 129, 0.4);
    }
    .detail-trigger-banner.intraday {
      background: rgba(245, 158, 11, 0.09);
      border-color: rgba(245, 158, 11, 0.4);
    }
    .dtb-top {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .dtb-pill {
      padding: 2px 9px;
      border-radius: 999px;
      font-size: 0.68rem;
      font-weight: 800;
      background: rgba(16, 185, 129, 0.22);
      color: #34d399;
      border: 1px solid rgba(16, 185, 129, 0.45);
    }
    .dtb-pill.intraday {
      background: rgba(245, 158, 11, 0.2);
      color: #fbbf24;
      border-color: rgba(245, 158, 11, 0.45);
    }
    .dtb-title { color: #f1f5f9; font-size: 0.82rem; }
    .dtb-ft {
      margin-left: auto;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.68rem;
      font-weight: 700;
      background: rgba(56, 189, 248, 0.16);
      color: #7dd3fc;
    }
    .dtb-ft.high {
      background: rgba(16, 185, 129, 0.2);
      color: #34d399;
    }
    .dtb-levels {
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      font-size: 0.76rem;
      color: #cbd5e1;
    }
    .dtb-checks {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      font-size: 0.7rem;
      color: #94a3b8;
    }
    :host-context([data-theme='light']) .dtb-title { color: #0f172a; }
    :host-context([data-theme='light']) .dtb-levels { color: #334155; }
  `]
})
export class StockDetailModalComponent implements OnInit, AfterViewInit, OnDestroy {
  @Input() standalonePage = false;
  @ViewChild('chartCanvas', { static: false }) canvasRef!: ElementRef<HTMLCanvasElement>;
  @ViewChild('recDateCell', { static: true }) recDateCell!: TemplateRef<any>;
  @ViewChild('recVerdictCell', { static: true }) recVerdictCell!: TemplateRef<any>;
  @ViewChild('recPriceCell', { static: true }) recPriceCell!: TemplateRef<any>;
  @ViewChild('recLevelsCell', { static: true }) recLevelsCell!: TemplateRef<any>;
  @ViewChild('recPatternCell', { static: true }) recPatternCell!: TemplateRef<any>;
  @ViewChild('recOutcomeCell', { static: true }) recOutcomeCell!: TemplateRef<any>;

  @HostListener('window:keydown.escape')
  onEscapeKey(): void {
    this.closeModal();
  }

  @HostListener('window:resize')
  onResize(): void {
    // Redraw chart if canvas is ready
    if (this.canvasRef) {
      this.drawChart();
    }
  }

  readonly tickOptions: { value: ChartInterval; label: string }[] = [
    { value: '15m', label: '15m' },
    { value: '30m', label: '30m' },
    { value: '1h', label: '1h' },
    { value: '1d', label: '1D' },
    { value: '1wk', label: '1W' },
    { value: '1mo', label: '1M' },
  ];

  readonly allChartOptions: { value: Exclude<ChartMode, 'price'>; label: string }[] = [
    { value: 'pe', label: 'PE Ratio' },
    { value: 'mcap_sales', label: 'Market Cap / Sales' },
    { value: 'sales_margin', label: 'Sales & Margin' },
    { value: 'ev_ebitda', label: 'EV / EBITDA' },
    { value: 'pb', label: 'Price to Book' },
    { value: 'mcap', label: 'Market Cap' },
    { value: 'sales', label: 'Sales' },
  ];

  readonly moreChartOptions: { value: Exclude<ChartMode, 'price' | 'pe'>; label: string }[] = [
    { value: 'sales_margin', label: 'Sales & Margin' },
    { value: 'ev_ebitda', label: 'EV / EBITDA' },
    { value: 'pb', label: 'Price to Book' },
    { value: 'mcap_sales', label: 'Market Cap / Sales' },
    { value: 'mcap', label: 'Market Cap' },
    { value: 'sales', label: 'Sales' },
  ];

  isCrMode(): boolean {
    const m = this.chartMode();
    return m === 'mcap' || m === 'sales';
  }

  fmtChartVal(v: number | null | undefined, d = 2): string {
    if (v == null || !Number.isFinite(v)) return 'N/A';
    if (this.isCrMode()) {
      if (Math.abs(v) >= 100000) return `₹${(v / 100000).toFixed(2)}L Cr`;
      return `₹${Math.round(v).toLocaleString('en-IN')} Cr`;
    }
    return `${v.toFixed(d)}x`;
  }

  fullscreen = signal(false);

  toggleFullscreen(): void {
    const next = !this.fullscreen();
    this.fullscreen.set(next);
    try {
      if (next && !document.fullscreenElement) {
        document.documentElement.requestFullscreen?.();
      } else if (!next && document.fullscreenElement) {
        document.exitFullscreen?.();
      }
    } catch { /* browser may block; CSS full-viewport layout still applies */ }
  }

  @HostListener('document:fullscreenchange')
  onFsChange(): void {
    if (!document.fullscreenElement && this.fullscreen()) this.fullscreen.set(false);
  }

  stocksStore = stocksStore;
  chartMode = signal<ChartMode>('price');
  showMoreChartsMenu = signal<boolean>(false);
  valuationChartData = signal<ValuationChartData | null>(null);
  private valChartLoadSeq = 0;
  private lastValLayout = { padLeft: 56, padRight: 64, plotW: 600, n: 0 };

  chartDays = signal<number>(365);
  chartInterval = signal<ChartInterval>('1d');
  chartNote = signal<string>('');
  candles = signal<Candle[]>([]);
  durationReturn = computed(() => {
    const list = this.candles();
    if (!list || list.length < 2) return null;
    const first = list[0];
    const last = list[list.length - 1];
    const startPrice = Number(first.close || first.open || 0);
    const endPrice = Number(last.close || last.open || 0);
    if (!Number.isFinite(startPrice) || startPrice <= 0 || !Number.isFinite(endPrice)) return null;
    const abs = endPrice - startPrice;
    const pct = (abs / startPrice) * 100;
    let high = -Infinity;
    let low = Infinity;
    for (const c of list) {
      if (typeof c.high === 'number' && c.high > high) high = c.high;
      if (typeof c.low === 'number' && c.low < low) low = c.low;
    }
    const d = this.chartDays();
    const labelMap: Record<number, string> = {
      30: '30D', 60: '60D', 90: '90D', 180: '6M', 365: '1Y', 1095: '3Y', 1825: '5Y'
    };
    return {
      label: labelMap[d] || `${d}D`,
      pct,
      abs,
      high: Number.isFinite(high) ? high : endPrice,
      low: Number.isFinite(low) ? low : startPrice,
      startDate: String((first as any).date || (first as any).time || ''),
      endDate: String((last as any).date || (last as any).time || ''),
    };
  });
  historyPatterns = signal<PatternResult[]>([]);
  showProjection = signal<boolean>(true);
  showEmaCrossover = signal<boolean>(true);
  showVolume = signal<boolean>(true);
  isLoadingChart = signal<boolean>(false);
  isAnalyzing = signal<boolean>(false);
  chartTooltip = signal<string>('');
  activeFinTab = signal<'income' | 'balance' | 'cashflow'>('income');
  hoveredSlotIdx = signal<number | null>(null);

  recHistoryEntries = signal<RecHistoryEntry[]>([]);
  recHistorySummary = signal<RecHistorySummary | null>(null);
  recHistoryDays = signal<number>(180);
  isLoadingRecHistory = signal<boolean>(false);
  recHistoryError = signal<string>('');
  recVerdictFilter = signal<'ALL' | 'BUY' | 'ACCUMULATE' | 'HOLD' | 'SELL'>('ALL');
  recResultFilter = signal<'ALL' | 'green' | 'red' | 'pending'>('ALL');
  private recHistLoadSeq = 0;

  recHistoryColumns!: StoxGridColumn<RecHistoryEntry>[];

  private lastChartLayout = {
    padLeft: 10,
    padRight: 82,
    plotW: 600,
    n: 0,
    totalSlots: 1,
    projBars: 0,
    lastClose: 0,
  };

  emaMetrics = computed<EmaMetrics>(() => this.computeEmaMetrics(this.candles()));

  emaCrossoverStatus = computed(() => {
    const m = this.emaMetrics();
    if (!m.ema5.length) return null;
    return {
      alignment: m.alignment,
      lastEma5: m.lastEma5,
      lastEma13: m.lastEma13,
      lastEma26: m.lastEma26,
      latestCross: m.latestCross,
    };
  });

  recHitRate = computed(() => {
    const s = this.recHistorySummary();
    if (!s) return '—';
    const decided = (s.green || 0) + (s.red || 0);
    return decided > 0 ? `${Math.round((s.green / decided) * 100)}%` : '—';
  });

  filteredRecHistoryEntries = computed<RecHistoryEntry[]>(() => {
    const rows = this.recHistoryEntries();
    const vf = this.recVerdictFilter();
    const rf = this.recResultFilter();
    return rows.filter(r => {
      if (rf !== 'ALL' && r.result !== rf) return false;
      if (vf === 'ALL') return true;
      const v = String(r.verdict || '').toUpperCase();
      if (vf === 'BUY') return v === 'BUY' || (v.includes('BUY') && !v.includes('ACCUMULATE'));
      if (vf === 'ACCUMULATE') return v.includes('ACCUMULATE');
      if (vf === 'HOLD') return v.includes('HOLD') || v.includes('NEUTRAL') || v.includes('WATCH');
      return v.includes('SELL') || v.includes('REDUCE') || v.includes('AVOID') || v.includes('EXIT');
    });
  });

  resetRecFilters(): void {
    this.recVerdictFilter.set('ALL');
    this.recResultFilter.set('ALL');
  }

  activeProjection = computed<ChartProjection | null>(() => {
    const s = this.selectedStock;
    if (!s) return null;

    const cands = this.candles();
    const lastCandleClose = cands.length > 0 ? Number(cands[cands.length - 1].close ?? cands[cands.length - 1].CLOSE_PRICE ?? 0) : 0;
    const lastClose = Number(s.price_info?.price || s.tech_output?.raw_indicators?.last_price || lastCandleClose || 0);
    if (!isFinite(lastClose) || lastClose <= 0) return null;

    const mergedPatterns: PatternResult[] = [
      ...(s.patterns || []),
      ...this.historyPatterns().filter(hp => !(s.patterns || []).some(sp => sp.name === hp.name)),
    ];

    const chosen =
      mergedPatterns.find(p => p.direction === 'Bullish' && p.is_pre_breakout && (p.week4_target || p.target_price)) ||
      mergedPatterns.find(p => (p.week4_target || p.target_price) && (p.breakout_trigger || p.entry_trigger || p.stop_loss));

    const parseRs = (val: any): number => {
      if (val == null) return 0;
      if (typeof val === 'number') return isFinite(val) ? val : 0;
      const m = String(val).replace(/,/g, '').match(/([0-9]+(?:\.[0-9]+)?)/);
      return m ? parseFloat(m[1]) : 0;
    };

    if (chosen) {
      const dir: 'Bullish' | 'Bearish' = String(chosen.direction || '').toLowerCase().includes('bearish') ? 'Bearish' : 'Bullish';
      const rawTarget = Number(chosen.week4_target ?? chosen.target_price ?? 0);
      const rawTrigger = Number(chosen.breakout_trigger ?? chosen.entry_trigger ?? lastClose);
      let rawStop = Number(chosen.stop_loss ?? 0);

      if (dir === 'Bullish' && rawTarget > lastClose) {
        const trigger = rawTrigger > 0 ? rawTrigger : lastClose;
        if (!rawStop || rawStop <= 0 || rawStop >= Math.min(lastClose, trigger)) {
          rawStop = Number((Math.min(lastClose, trigger) * 0.95).toFixed(2));
        }
        const targetLow = Number(chosen.week4_target_low ?? (trigger + (rawTarget - trigger) * 0.7));
        const upsidePct = Number(chosen.week4_upside_pct ?? (((rawTarget - trigger) / Math.max(trigger, 1e-6)) * 100));
        return {
          patternName: chosen.name,
          setupStage: chosen.setup_stage,
          entryWindow: chosen.entry_window,
          direction: 'Bullish',
          isPreBreakout: Boolean(chosen.is_pre_breakout),
          triggerPrice: trigger,
          targetPrice: rawTarget,
          targetLow: targetLow > trigger ? targetLow : Number((trigger + (rawTarget - trigger) * 0.7).toFixed(2)),
          stopLoss: rawStop,
          upsidePct,
          summary: chosen.projection_summary || '',
        };
      }
      if (dir === 'Bearish' && rawTarget > 0 && rawTarget < lastClose) {
        const trigger = rawTrigger > 0 ? rawTrigger : lastClose;
        if (!rawStop || rawStop <= Math.max(lastClose, trigger)) {
          rawStop = Number((Math.max(lastClose, trigger) * 1.05).toFixed(2));
        }
        const targetLow = Number((trigger - (trigger - rawTarget) * 0.7).toFixed(2));
        const upsidePct = Number((((rawTarget - trigger) / Math.max(trigger, 1e-6)) * 100).toFixed(2));
        return {
          patternName: chosen.name,
          setupStage: chosen.setup_stage,
          entryWindow: chosen.entry_window,
          direction: 'Bearish',
          isPreBreakout: false,
          triggerPrice: trigger,
          targetPrice: rawTarget,
          targetLow,
          stopLoss: rawStop,
          upsidePct,
          summary: chosen.projection_summary || '',
        };
      }
    }

    // Fallback to synthesizer structured signal levels if no pattern has projection levels
    const sig = s.synth_output?.structured_signal;
    if (!sig) return null;
    const verdict = String(sig.action_verdict || '').toUpperCase();
    const tgt = Number(sig.target_num || parseRs(sig.when_to_sell_target));
    const sl = Number(sig.stop_num || parseRs(sig.stop_loss));
    const entryNum = parseRs(sig.when_to_buy_entry) || lastClose;

    if (verdict !== 'SELL' && tgt > lastClose && sl > 0 && sl < lastClose) {
      const trig = entryNum > 0 && entryNum < tgt ? entryNum : lastClose;
      const upsidePct = Number((((tgt - lastClose) / lastClose) * 100).toFixed(2));
      return {
        patternName: sig.chart_patterns && sig.chart_patterns !== 'N/A' ? sig.chart_patterns : 'Quantitative Swing Target',
        setupStage: sig.pre_breakout_projection?.setup_stage,
        entryWindow: sig.pre_breakout_projection?.entry_window || '1–3 Weeks',
        direction: 'Bullish',
        isPreBreakout: Boolean(sig.pre_breakout_projection),
        triggerPrice: trig,
        targetPrice: tgt,
        targetLow: Number((trig + (tgt - trig) * 0.7).toFixed(2)),
        stopLoss: sl,
        upsidePct,
        summary: sig.pre_breakout_projection?.projection_summary || sig.actionable_recommendation || '',
      };
    }

    if (verdict === 'SELL' && tgt > 0 && tgt < lastClose && sl > lastClose) {
      const upsidePct = Number((((tgt - lastClose) / lastClose) * 100).toFixed(2));
      return {
        patternName: sig.chart_patterns && sig.chart_patterns !== 'N/A' ? sig.chart_patterns : 'Bearish Risk Projection',
        direction: 'Bearish',
        isPreBreakout: false,
        triggerPrice: lastClose,
        targetPrice: tgt,
        targetLow: Number((lastClose - (lastClose - tgt) * 0.7).toFixed(2)),
        stopLoss: sl,
        upsidePct,
        summary: sig.actionable_recommendation || '',
      };
    }

    return null;
  });

  triggerCrossBanner = computed(() => {
    const s = this.selectedStock;
    const proj = this.activeProjection();
    if (!s || !proj || proj.direction !== 'Bullish' || proj.triggerPrice <= 0) return null;

    const cands = this.candles();
    const tech = (s.tech_output?.raw_indicators || {}) as any;
    const livePrice = Number(bestPrice(s).price ?? tech.last_price ?? 0);
    const lastC = cands.length > 0 ? cands[cands.length - 1] : null;
    const dailyClose = lastC ? Number(lastC.close ?? lastC.CLOSE_PRICE ?? livePrice) : livePrice;
    const effPrice = livePrice > 0 ? livePrice : dailyClose;
    if (!isFinite(effPrice) || effPrice < proj.triggerPrice) return null;

    const crossedPct = ((effPrice - proj.triggerPrice) / proj.triggerPrice) * 100;
    if (crossedPct > 5.5) return null;

    const dailyConfirmed = dailyClose >= proj.triggerPrice;
    const hi = lastC ? Number(lastC.high ?? lastC.HIGH_PRICE ?? effPrice) : effPrice;
    const lo = lastC ? Number(lastC.low ?? lastC.LOW_PRICE ?? effPrice) : effPrice;
    const clv = hi > lo ? Math.max(0, Math.min(1, (dailyClose - lo) / (hi - lo))) : 0.75;
    const clvPct = Math.round(clv * 100);

    const topPat = (s.patterns || []).find(p => p.name === proj.patternName) || (s.patterns && s.patterns[0]) || null;
    const rvol = topPat?.rvol ?? tech.rvol ?? null;
    const emaAligned = this.emaMetrics().alignment === 'bullish';

    let ftScore = 0;
    if (clv >= 0.75) ftScore += 30;
    else if (clv >= 0.60) ftScore += 20;
    else if (clv >= 0.45) ftScore += 8;

    if (rvol != null) {
      if (Number(rvol) >= 1.8) ftScore += 25;
      else if (Number(rvol) >= 1.3) ftScore += 18;
      else if (Number(rvol) >= 1.0) ftScore += 8;
    } else {
      ftScore += 10;
    }

    if (crossedPct <= 2.5) ftScore += 20;
    else if (crossedPct <= 4.5) ftScore += 12;

    if (emaAligned) ftScore += 15;
    if (Number(tech.up_down_vol_ratio ?? 0) >= 1.25) ftScore += 10;

    ftScore = Math.max(0, Math.min(100, ftScore));
    const followThroughGrade = (dailyConfirmed && ftScore >= 75 && clv >= 0.60 && crossedPct <= 4.0)
      ? 'HIGH'
      : (ftScore >= 55 ? 'MODERATE' : 'LOW');

    const targetPrice = proj.targetPrice > effPrice ? proj.targetPrice : Number((effPrice * 1.10).toFixed(2));
    const stopLoss = proj.stopLoss > 0 && proj.stopLoss < effPrice ? proj.stopLoss : Number((effPrice * 0.95).toFixed(2));
    const profitPct = ((targetPrice - effPrice) / effPrice) * 100;
    const riskPct = ((effPrice - stopLoss) / effPrice) * 100;
    const rrRatio = profitPct / Math.max(riskPct, 0.1);

    return {
      patternName: proj.patternName,
      dailyConfirmed,
      triggerPrice: proj.triggerPrice,
      currentPrice: effPrice,
      crossedPct,
      targetPrice,
      stopLoss,
      profitPct,
      rrRatio,
      clvPct,
      rvol: rvol != null ? Number(rvol) : null,
      emaAligned,
      followThroughScore: ftScore,
      followThroughGrade,
    };
  });

  constructor() {
    // Whenever selectedStock changes or modal opens, trigger chart and recommendation history loads
    effect(() => {
      const stock = this.stocksStore.selectedStock();
      if (stock) {
        setTimeout(() => {
          this.loadCandles();
          this.loadRecommendationHistory(stock.symbol);
        }, 10);
      }
    });
  }

  get selectedStock(): Stock | null {
    return this.stocksStore.selectedStock();
  }

  get verdictLabel(): string {
    const s = this.selectedStock;
    if (!s) return 'N/A';
    return (s.synth_output?.structured_signal?.action_verdict || getStockBucket(s)).toUpperCase();
  }

  get verdictClass(): string {
    const v = this.verdictLabel;
    if (v.includes('BUY')) return 'verdict-buy';
    if (v.includes('ACCUMULATE')) return 'verdict-accumulate';
    if (v.includes('SELL')) return 'verdict-sell';
    return 'verdict-hold';
  }

  patternStageClass(stage?: string): string {
    if (stage === 'IMMINENT_BREAKOUT') return 'stage-imminent';
    if (stage === 'FORMING_PRE_BREAKOUT') return 'stage-forming';
    if (stage === 'FRESH_BREAKOUT') return 'stage-fresh';
    if (stage === 'EXTENDED_LATE') return 'stage-late';
    return 'stage-neutral';
  }

  patternStageLabel(stage?: string, win?: string): string {
    if (stage === 'IMMINENT_BREAKOUT') return '⚡ Near Pivot (Watch Close)';
    if (stage === 'FORMING_PRE_BREAKOUT') return '⏳ Forming Setup (2–5d)';
    if (stage === 'FRESH_BREAKOUT') return '✅ Confirmed Close > Pivot';
    if (stage === 'EXTENDED_LATE') return '⚠️ Extended (Wait Pullback)';
    return win || stage || '';
  }

  fundData = computed(() => {
    const s = this.selectedStock;
    if (!s) return null;
    return s.fund_output?.raw_fundamentals || {};
  });

  forensicData = computed(() => {
    const s = this.selectedStock;
    if (!s) return null;
    return s.fund_output?.forensic_analysis || null;
  });

  companyProfile = computed(() => {
    const fd = this.forensicData();
    const s = this.selectedStock;
    if (!fd && !s) return null;
    const gov = fd?.governance_telemetry || {};
    const eq = fd?.earnings_quality || {};
    return {
      ticker: s?.symbol,
      name: s?.name,
      governanceGrade: gov.governance_grade || 'UNAUDITED',
      promoterHoldingPct: gov.promoter_holding_pct ?? null,
      promoterPledgePct: gov.promoter_pledge_pct ?? null,
      earningsQuality: (eq && eq.reported_pat != null) ? {
        reportedPAT: eq.reported_pat,
        adjustedPAT: eq.adjusted_pat,
        sustainablePAT: eq.sustainable_pat
      } : null,
      forensicAnalysis: fd
    };
  });

  confirmationScorecard = computed(() => {
    const s = this.selectedStock;
    if (!s) return null;

    const tech = (s.tech_output?.raw_indicators || {}) as any;
    const sig = (s.synth_output?.structured_signal || {}) as any;
    const proj = this.activeProjection();
    const topPat = (s.patterns && s.patterns[0]) ? s.patterns[0] : null;
    const ltp = Number(bestPrice(s).price ?? tech.last_price ?? 0);
    const candles = this.candles();

    const breakoutChecks: ConfirmationCheckItem[] = [];
    const technicalChecks: ConfirmationCheckItem[] = [];
    const evidenceChecks: ConfirmationCheckItem[] = [];

    // 1. Daily Candle Close > Trigger
    const trigger = proj?.triggerPrice ?? topPat?.breakout_trigger ?? topPat?.entry_trigger ?? null;
    const lastCandleClose = candles.length ? Number(candles[candles.length - 1].close ?? ltp) : ltp;
    const dailyConfirmed = topPat?.daily_close_confirmed ?? (trigger != null && trigger > 0 ? lastCandleClose >= trigger : false);
    const intradayCross = trigger != null && trigger > 0 && ltp >= trigger && !dailyConfirmed;
    if (trigger != null && trigger > 0) {
      if (dailyConfirmed) {
        breakoutChecks.push({
          label: 'Daily Close > Trigger',
          status: 'bullish',
          detail: `Closed Rs.${lastCandleClose.toFixed(2)} >= Rs.${trigger.toFixed(2)}`,
          group: 'breakout',
        });
      } else if (intradayCross) {
        breakoutChecks.push({
          label: 'Daily Close > Trigger',
          status: 'neutral',
          detail: `Intraday Rs.${ltp.toFixed(2)} > Rs.${trigger.toFixed(2)} (await close)`,
          group: 'breakout',
        });
      } else if (proj?.stopLoss && ltp > 0 && ltp < proj.stopLoss) {
        breakoutChecks.push({
          label: 'Daily Close > Trigger',
          status: 'bearish',
          detail: `Below stop loss Rs.${proj.stopLoss.toFixed(2)}`,
          group: 'breakout',
        });
      } else {
        const dist = ltp > 0 ? (((trigger - ltp) / ltp) * 100).toFixed(1) : '0.0';
        breakoutChecks.push({
          label: 'Daily Close > Trigger',
          status: 'neutral',
          detail: `+${dist}% below pivot Rs.${trigger.toFixed(2)}`,
          group: 'breakout',
        });
      }
    }

    // 2. Volume >= 1.5x 20-day average
    const rvol = Number(topPat?.rvol ?? tech.rvol ?? 0);
    const hasRvol = topPat?.rvol != null || tech.rvol != null;
    if (hasRvol && rvol > 0) {
      breakoutChecks.push({
        label: 'Volume >= 1.5x 20D Avg',
        status: rvol >= 1.5 ? 'bullish' : (rvol < 1.0 ? 'bearish' : 'neutral'),
        detail: `Current RVOL: ${rvol.toFixed(2)}x ${rvol >= 1.5 ? '(strong surge)' : '(below 1.5x threshold)'}`,
        group: 'breakout',
      });
    } else {
      breakoutChecks.push({
        label: 'Volume >= 1.5x 20D Avg',
        status: 'neutral',
        detail: 'RVOL telemetry pending',
        group: 'breakout',
      });
    }

    // 3. Next-Session Hold / Retest
    let retestHold = Boolean(topPat?.retest_hold_confirmed);
    if (!retestHold && trigger != null && trigger > 0 && candles.length >= 2) {
      const prevC = Number(candles[candles.length - 2].close ?? 0);
      const currC = Number(candles[candles.length - 1].close ?? 0);
      retestHold = prevC > trigger && currC >= trigger;
    }
    breakoutChecks.push({
      label: 'Next-Session Hold / Retest',
      status: retestHold ? 'bullish' : 'neutral',
      detail: retestHold
        ? (topPat?.confirmation_status === 'RETEST_HOLD' ? 'Retested pivot & held above' : '2+ sessions held above pivot')
        : 'Awaiting post-breakout hold/retest',
      group: 'breakout',
    });

    // 4. Market & Sector Regime
    const regimeOk = topPat?.regime_ok;
    const rsAlpha = tech.rs_63d_alpha_pct != null ? Number(tech.rs_63d_alpha_pct) : null;
    if (regimeOk === true) {
      breakoutChecks.push({
        label: 'Market & Sector Regime',
        status: 'bullish',
        detail: 'Broader market & sector breadth healthy',
        group: 'breakout',
      });
    } else if (regimeOk === false) {
      breakoutChecks.push({
        label: 'Market & Sector Regime',
        status: 'bearish',
        detail: 'Weak broader market or sector breadth',
        group: 'breakout',
      });
    } else if (rsAlpha !== null) {
      breakoutChecks.push({
        label: 'Relative Strength vs Nifty',
        status: rsAlpha >= 0 ? 'bullish' : 'bearish',
        detail: `63D Alpha: ${rsAlpha >= 0 ? '+' : ''}${rsAlpha.toFixed(1)}%`,
        group: 'breakout',
      });
    }

    // 5. Trend vs SMA 50
    const sma50 = Number(tech.sma_50 ?? 0);
    if (sma50 > 0 && ltp > 0) {
      technicalChecks.push({
        label: 'Trend vs 50-DMA',
        status: ltp >= sma50 ? 'bullish' : 'bearish',
        detail: `LTP Rs.${ltp.toFixed(1)} vs SMA50 Rs.${sma50.toFixed(1)}`,
        group: 'technical',
      });
    }

    // 6. RSI Momentum
    const rsi = tech.rsi_14 != null ? Number(tech.rsi_14) : null;
    if (rsi !== null) {
      const rsiStatus = (rsi >= 46 && rsi <= 68) ? 'bullish' : ((rsi < 40 || rsi > 75) ? 'bearish' : 'neutral');
      technicalChecks.push({
        label: 'Momentum (RSI 14)',
        status: rsiStatus,
        detail: `RSI ${rsi.toFixed(1)} ${rsi > 70 ? '(overbought)' : (rsi < 40 ? '(weak)' : '(healthy zone)')}`,
        group: 'technical',
      });
    }

    // 7. 20D Up/Down Volume Flow
    const ud = tech.up_down_vol_ratio != null ? Number(tech.up_down_vol_ratio) : null;
    if (ud !== null) {
      technicalChecks.push({
        label: 'Inst. Accumulation (20D U/D)',
        status: ud >= 1.2 ? 'bullish' : (ud < 0.9 ? 'bearish' : 'neutral'),
        detail: `${ud.toFixed(2)}x ${ud >= 1.2 ? 'accumulation' : (ud < 0.9 ? 'distribution' : 'balanced')}`,
        group: 'technical',
      });
    }

    // 8. Pattern Direction Balance
    const pats = s.patterns || [];
    const bullPats = pats.filter(p => String(p.direction || '').toLowerCase().includes('bull')).length;
    const bearPats = pats.filter(p => String(p.direction || '').toLowerCase().includes('bear')).length;
    if (pats.length > 0) {
      technicalChecks.push({
        label: 'Chart Pattern Bias',
        status: bullPats > bearPats ? 'bullish' : (bearPats > bullPats ? 'bearish' : 'neutral'),
        detail: `${bullPats} bullish vs ${bearPats} bearish pattern(s)`,
        group: 'technical',
      });
    }

    // 9. Synthesizer Evidence Breakdown (if present)
    const evList = Array.isArray(sig.evidence_breakdown) ? sig.evidence_breakdown : [];
    for (const ev of evList.slice(0, 6)) {
      const val = Number(ev.value ?? 0);
      evidenceChecks.push({
        label: String(ev.signal || 'Signal'),
        status: val > 0 ? 'bullish' : (val < 0 ? 'bearish' : 'neutral'),
        detail: String(ev.note || (val > 0 ? `+${val}` : `${val}`)),
        group: 'evidence',
      });
    }

    const all = [...breakoutChecks, ...technicalChecks, ...evidenceChecks];
    const bullCount = all.filter(c => c.status === 'bullish').length;
    const bearCount = all.filter(c => c.status === 'bearish').length;
    const neutralCount = all.filter(c => c.status === 'neutral').length;
    const decisive = Math.max(1, bullCount + bearCount);
    const bullPct = Math.round((bullCount / decisive) * 100);
    const bearPct = 100 - bullPct;

    let biasLabel = 'Mixed / Wait';
    let biasClass = 'mixed';
    if (bullCount >= bearCount + 2) {
      biasLabel = 'Bullish Confirmed';
      biasClass = 'bull';
    } else if (bearCount >= bullCount + 2) {
      biasLabel = 'Bearish Bias';
      biasClass = 'bear';
    }

    return {
      breakoutChecks,
      technicalChecks,
      evidenceChecks,
      bullCount,
      bearCount,
      neutralCount,
      bullPct,
      bearPct,
      biasLabel,
      biasClass,
    };
  });

  readonly mlSignal = computed(() => {
    const s = this.selectedStock;
    const sig = s?.synth_output?.structured_signal;
    const prob = sig?.ml_win_prob;
    if (typeof prob !== 'number' || !Number.isFinite(prob)) return null;
    const tier = String(sig?.ml_tier || (prob >= 65 ? 'HIGH_CONVICTION' : prob >= 55 ? 'MODERATE' : 'LOW'));
    const tierLabel = tier === 'HIGH_CONVICTION' ? 'High' : tier === 'MODERATE' ? 'Moderate' : 'Low';
    const drivers = Array.isArray(sig?.ml_drivers) ? sig!.ml_drivers!.slice(0, 3) : [];
    return { prob, tier, tierLabel, drivers };
  });

  techLevels = computed(() => {
    const s = this.selectedStock;
    if (!s) return null;

    const tech = s.tech_output?.raw_indicators || ({} as any);
    const hist = s.hist_output || {};

    const udRatio = tech.up_down_vol_ratio;
    let udText = 'Pending';
    let udColor = '#94a3b8';
    if (udRatio != null) {
      if (udRatio >= 1.25) { udText = `${udRatio.toFixed(2)}x (Institutional Accumulation)`; udColor = '#34d399'; }
      else if (udRatio <= 0.75) { udText = `${udRatio.toFixed(2)}x (Institutional Distribution)`; udColor = '#ef4444'; }
      else { udText = `${udRatio.toFixed(2)}x (Neutral Flow)`; udColor = '#94a3b8'; }
    }

    const swing20 = (tech.swing_low_20 && tech.swing_high_20)
      ? `Rs.${tech.swing_low_20} (Floor) — Rs.${tech.swing_high_20} (Hurdle)`
      : 'Consolidation Range';

    const swing60 = (tech.swing_low_60 && tech.swing_high_60)
      ? `Rs.${tech.swing_low_60} — Rs.${tech.swing_high_60}`
      : 'N/A';

    const h52 = tech.high_52w || hist['52w_high'];
    const l52 = tech.low_52w || hist['52w_low'];
    let pct52 = tech.pct_from_52w_high;
    const curP = s.price_info?.price || tech.last_price;
    if (pct52 == null && h52 && curP) {
      pct52 = Number(((curP - h52) / h52 * 100).toFixed(1));
    }
    const range52 = (h52 && l52)
      ? `Rs.${l52} — Rs.${h52} ${pct52 != null ? `(${pct52 > 0 ? '+' : ''}${pct52}% from High)` : ''}`
      : 'N/A';

    return { udText, udColor, swing20, swing60, range52 };
  });

  newsDigest = computed(() => {
    const s = this.selectedStock;
    return s?.news_output?.analysis || '';
  });

  ltSignal = computed(() => {
    const s = this.selectedStock;
    if (!s) return null;
    return s.long_term_signal || s.synth_output?.structured_signal?.long_term_signal || {};
  });

  parsedReport = computed(() => {
    const s = this.selectedStock;
    const report = s?.synth_output?.final_report;
    return parseMarkdown(report);
  });

  ngOnInit(): void {
    this.recHistoryColumns = [
      {
        id: 'as_of_date',
        header: 'Date',
        accessorFn: r => r.as_of_date,
        cellTemplate: this.recDateCell,
        sortable: true,
      },
      {
        id: 'verdict',
        header: 'Verdict',
        accessorFn: r => r.verdict || '',
        cellTemplate: this.recVerdictCell,
        sortable: true,
      },
      {
        id: 'price',
        header: 'Call Price',
        accessorFn: r => r.price ?? -Infinity,
        cellTemplate: this.recPriceCell,
        sortable: true,
        align: 'right',
        cellClass: 'col-num',
      },
      {
        id: 'levels',
        header: 'Target / Stop',
        accessorFn: r => r.target ?? -Infinity,
        cellTemplate: this.recLevelsCell,
        sortable: true,
      },
      {
        id: 'pattern',
        header: 'Pattern & Stage',
        accessorFn: r => r.chart_pattern || '',
        cellTemplate: this.recPatternCell,
        sortable: true,
        cellClass: 'col-pattern',
      },
      {
        id: 'outcome',
        header: 'Outcome / Return',
        accessorFn: r => r.return_since_pct ?? -Infinity,
        cellTemplate: this.recOutcomeCell,
        sortable: true,
        align: 'right',
      },
    ];
    this.loadCandles();
    if (this.selectedStock) {
      this.loadRecommendationHistory(this.selectedStock.symbol);
    }
  }

  ngAfterViewInit(): void {
    setTimeout(() => this.drawChart(), 50);
  }

  ngOnDestroy(): void {}

  changeDays(days: number): void {
    this.chartDays.set(days);
    this.loadActiveChart();
  }

  changeInterval(interval: ChartInterval): void {
    this.chartInterval.set(interval);
    this.loadCandles();
  }

  isMoreChartMode(): boolean {
    const m = this.chartMode();
    return m !== 'price' && m !== 'pe';
  }

  moreChartLabel(): string {
    const m = this.chartMode();
    const match = this.moreChartOptions.find(o => o.value === m);
    return match ? match.label : 'More';
  }

  activeChartTitle(): string {
    const m = this.chartMode();
    if (m === 'price') return 'Price';
    if (m === 'pe') return 'PE Ratio';
    const match = this.moreChartOptions.find(o => o.value === m);
    return match ? match.label : 'Valuation';
  }

  toggleMoreChartsMenu(e: MouseEvent): void {
    e.stopPropagation();
    this.showMoreChartsMenu.update(v => !v);
  }

  @HostListener('document:click')
  onDocumentClick(): void {
    if (this.showMoreChartsMenu()) {
      this.showMoreChartsMenu.set(false);
    }
  }

  changeChartMode(mode: ChartMode): void {
    this.showMoreChartsMenu.set(false);
    if (this.chartMode() === mode) return;
    this.chartMode.set(mode);
    this.hoveredSlotIdx.set(null);
    this.chartTooltip.set('');
    this.loadActiveChart();
  }

  private loadActiveChart(): void {
    if (this.chartMode() === 'price') {
      this.loadCandles();
    } else {
      this.loadValuationChart();
    }
  }

  toggleProjection(): void {
    this.showProjection.update(v => !v);
    setTimeout(() => this.drawChart(), 10);
  }

  toggleEmaCrossover(): void {
    this.showEmaCrossover.update(v => !v);
    setTimeout(() => this.drawChart(), 10);
  }

  toggleVolume(): void {
    this.showVolume.update(v => !v);
    setTimeout(() => this.drawChart(), 10);
  }

  changeRecHistoryDays(days: number): void {
    this.recHistoryDays.set(days);
    if (this.selectedStock) {
      this.loadRecommendationHistory(this.selectedStock.symbol);
    }
  }

  fmtRecDate(d: string): string {
    return formatDate(d);
  }

  recVerdictClass(verdict?: string | null): string {
    const v = String(verdict || '').toUpperCase();
    if (v.includes('BUY')) return 'verdict-buy';
    if (v.includes('ACCUMULATE')) return 'verdict-accumulate';
    if (v.includes('SELL') || v.includes('REDUCE')) return 'verdict-sell';
    return 'verdict-hold';
  }

  recOutcomeLabel(row: RecHistoryEntry): string {
    if (row.outcome === 'HIT_TARGET') {
      return `🎯 Target Hit${row.outcome_date ? ' (' + formatDate(row.outcome_date) + ')' : ''}`;
    }
    if (row.outcome === 'HIT_STOP') {
      return `🛑 Stop Hit${row.outcome_date ? ' (' + formatDate(row.outcome_date) + ')' : ''}`;
    }
    if (row.result === 'green') return '▲ Favorable';
    if (row.result === 'red') return '▼ Adverse';
    if (row.result === 'neutral') return '• Flat / Hold';
    return '⏳ Open';
  }

  async loadRecommendationHistory(symbol?: string): Promise<void> {
    const sym = (symbol || this.selectedStock?.symbol || '').toUpperCase().trim();
    if (!sym) return;

    const seq = ++this.recHistLoadSeq;
    this.isLoadingRecHistory.set(true);
    this.recHistoryError.set('');

    try {
      const res = await apiService.getSignalHistory(this.recHistoryDays(), 'all', sym);
      if (seq !== this.recHistLoadSeq) return;
      const stocks = Array.isArray(res?.stocks) ? res.stocks : [];
      const match = stocks.find((st: any) => String(st.symbol || '').toUpperCase() === sym) || stocks[0];
      const entries: RecHistoryEntry[] = Array.isArray(match?.entries) ? match.entries : [];
      this.recHistoryEntries.set(entries);
      this.recHistorySummary.set(res?.summary || null);
    } catch (e: any) {
      if (seq !== this.recHistLoadSeq) return;
      this.recHistoryEntries.set([]);
      this.recHistorySummary.set(null);
      this.recHistoryError.set(e?.message || 'Could not load recommendation history.');
    } finally {
      if (seq === this.recHistLoadSeq) {
        this.isLoadingRecHistory.set(false);
      }
    }
  }

  aboutExpanded = signal(false);

  toggleAbout(): void {
    this.aboutExpanded.update(v => !v);
  }

  get staleDataMessage(): string | null {
    const s = this.selectedStock;
    if (!s) return null;
    const pi: any = s.price_info;
    const isLive = (pi?.kind || pi?.source) === 'quote';
    const tsRaw = pi?.quote_ts || pi?.fetched_at || pi?.as_of || s.synth_output?.as_of_date;
    const nowIst = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Kolkata' }));
    const day = nowIst.getDay();
    const mins = nowIst.getHours() * 60 + nowIst.getMinutes();
    const isMarketHours = day >= 1 && day <= 5 && mins >= 555 && mins <= 930;

    let stale = !!s.is_stale;
    if (!stale) {
      if (!tsRaw) {
        stale = !isLive;
      } else {
        const parsed = new Date(tsRaw);
        const ageMs = isNaN(parsed.getTime()) ? Infinity : (Date.now() - parsed.getTime());
        stale = isMarketHours ? (!isLive || ageMs > 30 * 60 * 1000) : (ageMs > 24 * 60 * 60 * 1000);
      }
    }
    if (!stale) return null;
    const asOfLabel = tsRaw ? `as of ${String(tsRaw).replace('T', ' ').slice(0, 16)}` : 'cached EOD snapshot';
    return `Displayed price (${asOfLabel}) is not live and may differ from current market LTP.`;
  }

  get heroPriceInfo(): { price: number | null; priceFmt: string; chg: number | null; chgFmt: string } | null {
    const s = this.selectedStock;
    if (!s) return null;
    const bp = bestPrice(s);
    const price = bp.price ?? s.tech_output?.raw_indicators?.last_price ?? null;
    const chg = s.price_info?.change_pct ?? s.tech_output?.raw_indicators?.day_change_pct ?? null;
    return {
      price,
      priceFmt: price !== null ? fmtPrice(price) : '',
      chg,
      chgFmt: chg !== null && Number.isFinite(chg) ? `${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%` : '',
    };
  }

  formatMarketCap(cr: number | null | undefined): string {
    if (cr == null || !Number.isFinite(cr) || cr <= 0) return '';
    if (cr >= 100000) return `₹${(cr / 100000).toFixed(2)}L Cr`;
    return `₹${Math.round(cr).toLocaleString('en-IN')} Cr`;
  }

  cleanWebsite(url: string): string {
    return (url || '').replace(/^https?:\/\/(www\.)?/i, '').replace(/\/+$/, '');
  }

  closeModal(): void {
    if (this.standalonePage) {
      window.close();
      window.location.href = window.location.pathname;
      return;
    }
    this.stocksStore.selectSymbol(null);
  }

  openPeer(symbol: string): void {
    this.aboutExpanded.set(false);
    this.stocksStore.selectSymbol(symbol);
    this.loadCandles();
    this.loadRecommendationHistory(symbol);
  }

  async reAnalyze(): Promise<void> {
    const s = this.selectedStock;
    if (!s || this.isAnalyzing()) return;

    this.isAnalyzing.set(true);
    try {
      await apiService.reAnalyzeStock(s.symbol);
      alert(`Triggered multi-agent analysis for ${s.symbol}. Refreshing...`);
      setTimeout(async () => {
        const activeUniverse = this.stocksStore.activeUniverse();
        const stocks = await apiService.getStocks(activeUniverse);
        if (this.stocksStore.activeUniverse() === activeUniverse) {
          this.stocksStore.setStocks(stocks);
        }
        this.isAnalyzing.set(false);
        this.loadCandles();
        this.loadRecommendationHistory(s.symbol);
      }, 1500);
    } catch (e) {
      this.isAnalyzing.set(false);
      alert(`Could not start re-analysis: ${e}`);
    }
  }

  private loadCandles(): void {
    const s = this.selectedStock;
    if (!s) return;

    this.isLoadingChart.set(true);
    apiService.getHistory(s.symbol, this.chartDays(), this.chartInterval())
      .then(res => {
        this.candles.set(res.candles || []);
        this.historyPatterns.set(res.patterns || []);
        this.chartNote.set(res.note || '');
        this.isLoadingChart.set(false);
        setTimeout(() => this.drawChart(), 20);
      })
      .catch(() => {
        this.candles.set([]);
        this.historyPatterns.set([]);
        this.chartNote.set('');
        this.isLoadingChart.set(false);
        setTimeout(() => this.drawChart(), 20);
      });
  }

  private loadValuationChart(): void {
    const s = this.selectedStock;
    const mode = this.chartMode();
    if (!s || mode === 'price') return;

    const seq = ++this.valChartLoadSeq;
    this.isLoadingChart.set(true);
    this.chartNote.set('');
    apiService.getValuationChart(s.symbol, mode, this.chartDays())
      .then(res => {
        if (seq !== this.valChartLoadSeq) return;
        this.valuationChartData.set(res);
        this.chartNote.set(res.note || '');
        this.isLoadingChart.set(false);
        setTimeout(() => this.drawChart(), 20);
      })
      .catch(() => {
        if (seq !== this.valChartLoadSeq) return;
        this.valuationChartData.set({ symbol: s.symbol, chart_type: mode, points: [], note: 'Failed to load valuation chart data' });
        this.chartNote.set('Failed to load valuation chart data');
        this.isLoadingChart.set(false);
        setTimeout(() => this.drawChart(), 20);
      });
  }

  private computeEmaSeries(closes: number[], span: number): (number | null)[] {
    if (!closes.length) return [];
    const k = 2 / (span + 1);
    const out: (number | null)[] = [];
    let ema = closes[0];
    out.push(Number(ema.toFixed(2)));
    for (let i = 1; i < closes.length; i++) {
      ema = closes[i] * k + ema * (1 - k);
      out.push(Number(ema.toFixed(2)));
    }
    return out;
  }

  private computeEmaMetrics(candles: Candle[]): EmaMetrics {
    if (!candles || candles.length === 0) {
      return {
        ema5: [],
        ema13: [],
        ema26: [],
        crossovers: [],
        latestCross: null,
        alignment: 'mixed',
        lastEma5: null,
        lastEma13: null,
        lastEma26: null,
      };
    }

    const closes = candles.map(c => Number(c.close ?? c.CLOSE_PRICE ?? c.open ?? c.OPEN_PRICE ?? 0));
    const fallback5 = this.computeEmaSeries(closes, 5);
    const fallback13 = this.computeEmaSeries(closes, 13);
    const fallback26 = this.computeEmaSeries(closes, 26);

    const ema5 = candles.map((c, i) => (c.ema_5 != null && isFinite(Number(c.ema_5)) ? Number(c.ema_5) : fallback5[i]));
    const ema13 = candles.map((c, i) => (c.ema_13 != null && isFinite(Number(c.ema_13)) ? Number(c.ema_13) : fallback13[i]));
    const ema26 = candles.map((c, i) => (c.ema_26 != null && isFinite(Number(c.ema_26)) ? Number(c.ema_26) : fallback26[i]));

    const crossovers: EmaCrossEvent[] = [];
    const n = candles.length;
    for (let i = 1; i < n; i++) {
      const dt = String(candles[i].date ?? candles[i].DATE ?? '');
      const e5p = ema5[i - 1], e13p = ema13[i - 1], e26p = ema26[i - 1];
      const e5c = ema5[i], e13c = ema13[i], e26c = ema26[i];

      if (e13p != null && e26p != null && e13c != null && e26c != null) {
        if (e13p <= e26p && e13c > e26c) {
          crossovers.push({ pair: '13×26', type: 'bullish', date: dt, barsAgo: n - 1 - i, index: i });
        } else if (e13p >= e26p && e13c < e26c) {
          crossovers.push({ pair: '13×26', type: 'bearish', date: dt, barsAgo: n - 1 - i, index: i });
        }
      }

      if (e5p != null && e13p != null && e5c != null && e13c != null) {
        if (e5p <= e13p && e5c > e13c) {
          crossovers.push({ pair: '5×13', type: 'bullish', date: dt, barsAgo: n - 1 - i, index: i });
        } else if (e5p >= e13p && e5c < e13c) {
          crossovers.push({ pair: '5×13', type: 'bearish', date: dt, barsAgo: n - 1 - i, index: i });
        }
      }
    }

    const lastEma5 = ema5[n - 1] ?? null;
    const lastEma13 = ema13[n - 1] ?? null;
    const lastEma26 = ema26[n - 1] ?? null;
    let alignment: 'bullish' | 'bearish' | 'mixed' = 'mixed';
    if (lastEma5 != null && lastEma13 != null && lastEma26 != null) {
      if (lastEma5 > lastEma13 && lastEma13 > lastEma26) alignment = 'bullish';
      else if (lastEma5 < lastEma13 && lastEma13 < lastEma26) alignment = 'bearish';
    }

    return {
      ema5,
      ema13,
      ema26,
      crossovers,
      latestCross: crossovers.length ? crossovers[crossovers.length - 1] : null,
      alignment,
      lastEma5,
      lastEma13,
      lastEma26,
    };
  }

  private formatCompactVolume(vol: number): string {
    if (!isFinite(vol) || vol <= 0) return '0';
    if (vol >= 1e7) return `${(vol / 1e7).toFixed(2)}Cr`;
    if (vol >= 1e5) return `${(vol / 1e5).toFixed(1)}L`;
    if (vol >= 1e3) return `${(vol / 1e3).toFixed(1)}K`;
    return String(Math.round(vol));
  }

  private drawChart(): void {
    if (!this.canvasRef) return;
    const canvas = this.canvasRef.nativeElement;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(rect.width || 700, 400);
    const height = Math.max(rect.height || 410, 320);

    canvas.width = width * dpr;
    canvas.height = height * dpr;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    if (this.chartMode() !== 'price') {
      if (this.chartMode() === 'sales_margin') {
        this.drawSalesMarginChart(ctx, width, height);
      } else {
        this.drawValuationRatioChart(ctx, width, height);
      }
      return;
    }

    const candles = this.candles();
    if (!candles || candles.length === 0) {
      // Fallback: draw sparkline if available
      const s = this.selectedStock;
      if (s && s.sparkline && s.sparkline.length > 2) {
        this.drawSparklineFallback(ctx, width, height, s.sparkline);
        return;
      }
      ctx.fillStyle = '#64748b';
      ctx.font = '13px Inter, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('⏳ Syncing real-time candlestick telemetry...', width / 2, height / 2);
      return;
    }

    const n = candles.length;
    const proj = this.showProjection() ? this.activeProjection() : null;
    const projBars = proj ? Math.max(14, Math.min(22, Math.round(n * 0.25))) : 0;
    const totalSlots = Math.max(1, (n - 1) + projBars);
    const lastCandle = candles[n - 1];
    const lastClose = Number(lastCandle.close ?? lastCandle.CLOSE_PRICE ?? 0);

    const showEma = this.showEmaCrossover();
    const showVol = this.showVolume();
    const emaData = this.emaMetrics();

    let minP = Infinity;
    let maxP = -Infinity;

    candles.forEach((c, i) => {
      const lo = Number(c.low ?? c.LOW_PRICE ?? 0);
      const hi = Number(c.high ?? c.HIGH_PRICE ?? 0);
      if (lo > 0 && lo < minP) minP = lo;
      if (hi > maxP) maxP = hi;
      if (c.bb_lower != null && c.bb_lower > 0 && c.bb_lower < minP) minP = Number(c.bb_lower);
      if (c.bb_upper != null && c.bb_upper > maxP) maxP = Number(c.bb_upper);
      if (showEma) {
        for (const ev of [emaData.ema5[i], emaData.ema13[i], emaData.ema26[i]]) {
          if (ev != null && ev > 0) {
            if (ev < minP) minP = ev;
            if (ev > maxP) maxP = ev;
          }
        }
      }
    });

    if (proj && lastClose > 0) {
      for (const lvl of [proj.triggerPrice, proj.targetPrice, proj.targetLow, proj.stopLoss]) {
        if (isFinite(lvl) && lvl > lastClose * 0.5 && lvl < lastClose * 1.8) {
          if (lvl < minP) minP = lvl;
          if (lvl > maxP) maxP = lvl;
        }
      }
    }

    if (!isFinite(minP) || minP <= 0) minP = 100;
    if (!isFinite(maxP) || maxP <= minP) maxP = minP * 1.1;

    const pad = (maxP - minP) * 0.08 || 5;
    minP -= pad;
    maxP += pad;
    const rangeP = Math.max(maxP - minP, 0.01);

    const padTop = 18;
    const padBottom = 20;
    const padLeft = 10;
    const padRight = proj ? 84 : 58;
    const plotW = width - padLeft - padRight;
    const totalPlotH = height - padTop - padBottom;
    const paneGap = showVol ? 18 : 0;
    const plotH = showVol ? Math.round((totalPlotH - paneGap) * 0.75) : totalPlotH;
    const volTop = padTop + plotH + paneGap;
    const volH = showVol ? Math.max(40, totalPlotH - plotH - paneGap) : 0;

    this.lastChartLayout = { padLeft, padRight, plotW, n, totalSlots, projBars, lastClose };

    const priceToY = (p: number) => padTop + plotH - ((p - minP) / rangeP) * plotH;
    const idxToX = (i: number) => padLeft + (i / totalSlots) * plotW;

    // 0. Future 4-Week Projection Zone Backdrop
    const todayX = idxToX(n - 1);
    const endX = idxToX(totalSlots);
    if (proj && projBars > 0) {
      const isBull = proj.direction === 'Bullish';
      ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.045)' : 'rgba(239, 68, 68, 0.045)';
      ctx.fillRect(todayX, padTop, endX - todayX, plotH);

      // Vertical TODAY divider
      ctx.save();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.4)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(todayX, padTop);
      ctx.lineTo(todayX, padTop + totalPlotH);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = '#94a3b8';
      ctx.font = '600 9px Inter, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('TODAY', todayX, height - 5);
      ctx.fillStyle = isBull ? '#34d399' : '#f87171';
      ctx.fillText('4-WEEK PROJECTION', (todayX + endX) / 2, padTop + 10);

      for (let w = 1; w <= 4; w++) {
        const wx = todayX + ((endX - todayX) * w) / 4;
        ctx.fillStyle = '#64748b';
        ctx.font = '9px JetBrains Mono, monospace';
        ctx.fillText(`W${w}`, wx - (w === 4 ? 8 : 0), height - 5);
      }
    }

    // 1. Grid Lines
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.06)';
    ctx.lineWidth = 1;
    ctx.font = '10px JetBrains Mono, monospace';
    ctx.fillStyle = '#64748b';
    ctx.textAlign = 'left';

    const steps = 5;
    for (let i = 0; i <= steps; i++) {
      const p = minP + (rangeP / steps) * i;
      const y = priceToY(p);
      ctx.beginPath();
      ctx.moveTo(padLeft, y);
      ctx.lineTo(padLeft + plotW, y);
      ctx.stroke();

      ctx.fillText(p.toFixed(1), padLeft + plotW + 6, y + 3);
    }

    // 2. Bollinger Shading
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < n; i++) {
      const bbu = candles[i].bb_upper;
      if (bbu != null) {
        const x = idxToX(i);
        const y = priceToY(bbu);
        if (!started) { ctx.moveTo(x, y); started = true; }
        else { ctx.lineTo(x, y); }
      }
    }
    for (let i = n - 1; i >= 0; i--) {
      const bbl = candles[i].bb_lower;
      if (bbl != null) {
        const x = idxToX(i);
        const y = priceToY(bbl);
        ctx.lineTo(x, y);
      }
    }
    ctx.closePath();
    ctx.fillStyle = 'rgba(56, 189, 248, 0.08)';
    ctx.fill();

    // 3. Bollinger Band Lines
    ctx.lineWidth = 1.2;
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.6)';
    ctx.beginPath();
    let startedU = false;
    for (let i = 0; i < n; i++) {
      if (candles[i].bb_upper != null) {
        const x = idxToX(i);
        const y = priceToY(candles[i].bb_upper!);
        if (!startedU) { ctx.moveTo(x, y); startedU = true; }
        else { ctx.lineTo(x, y); }
      }
    }
    ctx.stroke();

    ctx.beginPath();
    let startedL = false;
    for (let i = 0; i < n; i++) {
      if (candles[i].bb_lower != null) {
        const x = idxToX(i);
        const y = priceToY(candles[i].bb_lower!);
        if (!startedL) { ctx.moveTo(x, y); startedL = true; }
        else { ctx.lineTo(x, y); }
      }
    }
    ctx.stroke();

    // 4. SMA 50 Line (Gold/Amber)
    ctx.lineWidth = 1.6;
    ctx.strokeStyle = '#f59e0b';
    ctx.beginPath();
    let startedSma = false;
    for (let i = 0; i < n; i++) {
      if (candles[i].sma_50 != null) {
        const x = idxToX(i);
        const y = priceToY(candles[i].sma_50!);
        if (!startedSma) { ctx.moveTo(x, y); startedSma = true; }
        else { ctx.lineTo(x, y); }
      }
    }
    ctx.stroke();

    // 5. Candlesticks
    const candleWidth = Math.max(1, Math.min(18, (plotW / (totalSlots + 1)) * 0.65));
    for (let i = 0; i < n; i++) {
      const c = candles[i];
      const open = Number(c.open ?? c.OPEN_PRICE ?? 0);
      const close = Number(c.close ?? c.CLOSE_PRICE ?? open);
      const high = Number(c.high ?? c.HIGH_PRICE ?? Math.max(open, close));
      const low = Number(c.low ?? c.LOW_PRICE ?? Math.min(open, close));

      const x = idxToX(i);
      const openY = priceToY(open);
      const closeY = priceToY(close);
      const highY = priceToY(high);
      const lowY = priceToY(low);

      const isUp = close >= open;
      const color = isUp ? '#10b981' : '#ef4444';
      ctx.strokeStyle = color;
      ctx.fillStyle = color;

      // Wick
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(x, highY);
      ctx.lineTo(x, lowY);
      ctx.stroke();

      // Body
      const topY = Math.min(openY, closeY);
      const bodyH = Math.max(2, Math.abs(openY - closeY));
      ctx.fillRect(x - candleWidth / 2, topY, candleWidth, bodyH);
    }

    // 5b. EMA Crossover (5, 13, 26) Overlay Curves & Crossover Markers
    if (showEma) {
      const drawEmaLine = (series: (number | null)[], color: string, lw: number) => {
        ctx.save();
        ctx.lineWidth = lw;
        ctx.strokeStyle = color;
        ctx.beginPath();
        let startedEma = false;
        for (let i = 0; i < n; i++) {
          const val = series[i];
          if (val != null) {
            const x = idxToX(i);
            const y = priceToY(val);
            if (!startedEma) { ctx.moveTo(x, y); startedEma = true; }
            else { ctx.lineTo(x, y); }
          }
        }
        ctx.stroke();
        ctx.restore();
      };

      drawEmaLine(emaData.ema26, '#f43f5e', 1.8);
      drawEmaLine(emaData.ema13, '#facc15', 1.6);
      drawEmaLine(emaData.ema5, '#22d3ee', 1.5);

      for (const cross of emaData.crossovers) {
        const c = candles[cross.index];
        const x = idxToX(cross.index);
        const hi = Number(c.high ?? c.HIGH_PRICE ?? c.close ?? 0);
        const lo = Number(c.low ?? c.LOW_PRICE ?? c.close ?? 0);
        const sz = cross.pair === '13×26' ? 5.5 : 4;
        ctx.save();
        if (cross.type === 'bullish') {
          const cy = Math.min(padTop + plotH - 4, priceToY(lo) + 10);
          ctx.fillStyle = '#10b981';
          ctx.beginPath();
          ctx.moveTo(x, cy - sz);
          ctx.lineTo(x - sz, cy + sz);
          ctx.lineTo(x + sz, cy + sz);
          ctx.closePath();
          ctx.fill();
        } else {
          const cy = Math.max(padTop + 6, priceToY(hi) - 10);
          ctx.fillStyle = '#ef4444';
          ctx.beginPath();
          ctx.moveTo(x, cy + sz);
          ctx.lineTo(x - sz, cy - sz);
          ctx.lineTo(x + sz, cy - sz);
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();
      }
    }

    // 5c. Volume Pane
    if (showVol && volH > 0) {
      const vols = candles.map(c => Math.max(0, Number(c.volume ?? c.VOLUME ?? 0)));
      const maxVol = Math.max(1, ...vols);

      // Divider & label
      ctx.save();
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(padLeft, volTop - 6);
      ctx.lineTo(padLeft + plotW, volTop - 6);
      ctx.stroke();

      ctx.fillStyle = '#64748b';
      ctx.font = '600 9px Inter, sans-serif';
      ctx.textAlign = 'left';
      ctx.fillText('VOLUME', padLeft + 2, volTop + 8);

      const volToY = (v: number) => volTop + volH - (v / maxVol) * (volH - 6);

      // Bars
      for (let i = 0; i < n; i++) {
        const v = vols[i];
        if (v <= 0) continue;
        const c = candles[i];
        const open = Number(c.open ?? c.OPEN_PRICE ?? 0);
        const close = Number(c.close ?? c.CLOSE_PRICE ?? open);
        const x = idxToX(i);
        const y = volToY(v);
        const barH = Math.max(1, volTop + volH - y);
        ctx.fillStyle = close >= open ? 'rgba(16, 185, 129, 0.55)' : 'rgba(239, 68, 68, 0.55)';
        ctx.fillRect(x - candleWidth / 2, y, candleWidth, barH);
      }

      // 20-bar Volume MA overlay
      if (n >= 5) {
        ctx.strokeStyle = 'rgba(245, 158, 11, 0.8)';
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        let vSum = 0;
        let startedVma = false;
        const win = 20;
        for (let i = 0; i < n; i++) {
          vSum += vols[i];
          if (i >= win) vSum -= vols[i - win];
          const denom = Math.min(i + 1, win);
          const vma = vSum / denom;
          const x = idxToX(i);
          const y = volToY(vma);
          if (!startedVma) { ctx.moveTo(x, y); startedVma = true; }
          else { ctx.lineTo(x, y); }
        }
        ctx.stroke();
      }

      // Volume right-axis ticks
      ctx.fillStyle = '#64748b';
      ctx.font = '9px JetBrains Mono, monospace';
      ctx.textAlign = 'left';
      ctx.fillText(this.formatCompactVolume(maxVol), padLeft + plotW + 6, volTop + 8);
      ctx.fillText(this.formatCompactVolume(maxVol / 2), padLeft + plotW + 6, volTop + volH / 2 + 3);
      ctx.restore();
    }

    // Crosshair on hover spanning price + volume panes
    const hIdx = this.hoveredSlotIdx();
    if (hIdx != null && hIdx >= 0 && hIdx <= totalSlots) {
      const hx = idxToX(hIdx);
      ctx.save();
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.5)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(hx, padTop);
      ctx.lineTo(hx, padTop + totalPlotH);
      ctx.stroke();
      ctx.restore();
    }

    // 6. 4-Week Target Cone, Trigger, Stop Loss & Trajectory Curve
    if (proj && projBars > 0 && lastClose > 0) {
      const isBull = proj.direction === 'Bullish';
      const lastCloseY = priceToY(lastClose);
      const trigY = priceToY(proj.triggerPrice);
      const targetY = priceToY(proj.targetPrice);
      const targetLowY = priceToY(proj.targetLow);
      const stopY = priceToY(proj.stopLoss);

      // Shaded Reward & Risk Bands in projection zone
      ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.08)' : 'rgba(239, 68, 68, 0.08)';
      ctx.fillRect(todayX, Math.min(trigY, targetY), endX - todayX, Math.abs(targetY - trigY));

      const riskAnchorY = isBull ? priceToY(Math.min(lastClose, proj.triggerPrice)) : priceToY(Math.max(lastClose, proj.triggerPrice));
      ctx.fillStyle = 'rgba(239, 68, 68, 0.06)';
      ctx.fillRect(todayX, Math.min(riskAnchorY, stopY), endX - todayX, Math.abs(stopY - riskAnchorY));

      // Horizontal dashed reference lines (Trigger, 4W Target, Stop Loss)
      const histAnchorX = idxToX(Math.max(0, n - 18));
      ctx.save();
      ctx.lineWidth = 1.3;
      ctx.setLineDash([5, 4]);

      ctx.strokeStyle = '#38bdf8';
      ctx.beginPath();
      ctx.moveTo(histAnchorX, trigY);
      ctx.lineTo(endX, trigY);
      ctx.stroke();

      ctx.strokeStyle = isBull ? '#10b981' : '#ef4444';
      ctx.beginPath();
      ctx.moveTo(todayX, targetY);
      ctx.lineTo(endX, targetY);
      ctx.stroke();

      ctx.strokeStyle = '#ef4444';
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(histAnchorX, stopY);
      ctx.lineTo(endX, stopY);
      ctx.stroke();
      ctx.restore();

      // Forecast cone polygon from breakout point to [targetLow, targetPrice] at W4
      const trigX = todayX + (endX - todayX) * (proj.isPreBreakout ? 0.14 : 0.05);
      ctx.beginPath();
      ctx.moveTo(trigX, trigY);
      ctx.lineTo(endX, targetY);
      ctx.lineTo(endX, targetLowY);
      ctx.closePath();
      ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.18)' : 'rgba(239, 68, 68, 0.16)';
      ctx.fill();

      // Primary 4W projected trajectory curve
      ctx.save();
      ctx.strokeStyle = isBull ? '#34d399' : '#f87171';
      ctx.lineWidth = 2.3;
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      ctx.moveTo(todayX, lastCloseY);
      ctx.lineTo(trigX, trigY);
      const ctrlX = (trigX + endX) / 2;
      const ctrlY = trigY + (targetY - trigY) * 0.62;
      ctx.quadraticCurveTo(ctrlX, ctrlY, endX, targetY);
      ctx.stroke();
      ctx.restore();

      // Key milestone dots (Trigger & W4 Target)
      ctx.fillStyle = '#38bdf8';
      ctx.beginPath();
      ctx.arc(trigX, trigY, 4, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = isBull ? '#10b981' : '#ef4444';
      ctx.beginPath();
      ctx.arc(endX, targetY, 4.5, 0, Math.PI * 2);
      ctx.fill();

      // Endpoint callout label inside chart
      const pctLabel = `${proj.upsidePct >= 0 ? '+' : ''}${proj.upsidePct.toFixed(1)}% (W4)`;
      ctx.font = '700 10px JetBrains Mono, monospace';
      ctx.fillStyle = isBull ? '#6ee7b7' : '#fca5a5';
      ctx.textAlign = 'right';
      const labelY = Math.max(padTop + 22, Math.min(padTop + plotH - 8, targetY + (isBull ? -8 : 14)));
      ctx.fillText(pctLabel, endX - 6, labelY);

      // Right-axis price pills with Y-overlap nudging
      const axisPills = [
        { y: targetY, text: `4W ${proj.targetPrice.toFixed(1)}`, bg: isBull ? '#065f46' : '#7f1d1d', fg: '#ecfdf5' },
        { y: trigY, text: `${isBull ? 'BUY>' : 'TRIG'} ${proj.triggerPrice.toFixed(1)}`, bg: '#075985', fg: '#e0f2fe' },
        { y: stopY, text: `SL ${proj.stopLoss.toFixed(1)}`, bg: '#7f1d1d', fg: '#fee2e2' },
      ].sort((a, b) => a.y - b.y);

      for (let i = 1; i < axisPills.length; i++) {
        if (axisPills[i].y - axisPills[i - 1].y < 15) {
          axisPills[i].y = axisPills[i - 1].y + 15;
        }
      }

      ctx.font = '700 9px JetBrains Mono, monospace';
      ctx.textAlign = 'left';
      for (const pill of axisPills) {
        const py = Math.max(padTop + 7, Math.min(padTop + plotH - 7, pill.y));
        const px = padLeft + plotW + 3;
        ctx.fillStyle = pill.bg;
        ctx.fillRect(px, py - 7, padRight - 6, 14);
        ctx.fillStyle = pill.fg;
        ctx.fillText(pill.text, px + 3, py + 3);
      }
    }
  }

  private drawSparklineFallback(ctx: CanvasRenderingContext2D, width: number, height: number, sparkline: number[]): void {
    const n = sparkline.length;
    const proj = this.showProjection() ? this.activeProjection() : null;
    const projBars = proj ? 8 : 0;
    const totalSlots = Math.max(1, (n - 1) + projBars);
    const lastClose = sparkline[n - 1];

    let minP = Math.min(...sparkline);
    let maxP = Math.max(...sparkline);
    if (proj) {
      for (const lvl of [proj.triggerPrice, proj.targetPrice, proj.stopLoss]) {
        if (isFinite(lvl) && lvl > lastClose * 0.5 && lvl < lastClose * 1.8) {
          minP = Math.min(minP, lvl);
          maxP = Math.max(maxP, lvl);
        }
      }
    }
    const pad = (maxP - minP) * 0.1 || 5;
    minP -= pad;
    maxP += pad;
    const rangeP = Math.max(maxP - minP, 0.01);

    const padLeft = 15;
    const padRight = proj ? 82 : 55;
    const plotW = width - padLeft - padRight;
    const plotH = height - 40;

    const toX = (i: number) => padLeft + (i / totalSlots) * plotW;
    const toY = (p: number) => 20 + plotH - ((p - minP) / rangeP) * plotH;

    const isUp = sparkline[n - 1] >= sparkline[0];
    const color = isUp ? '#10b981' : '#ef4444';

    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const x = toX(i);
      const y = toY(sparkline[i]);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();

    if (proj) {
      const todayX = toX(n - 1);
      const endX = toX(totalSlots);
      const isBull = proj.direction === 'Bullish';
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = isBull ? '#34d399' : '#f87171';
      ctx.beginPath();
      ctx.moveTo(todayX, toY(lastClose));
      ctx.lineTo(todayX + (endX - todayX) * 0.2, toY(proj.triggerPrice));
      ctx.lineTo(endX, toY(proj.targetPrice));
      ctx.stroke();
      ctx.restore();
    }
  }

  private drawValuationRatioChart(ctx: CanvasRenderingContext2D, width: number, height: number): void {
    const data = this.valuationChartData();
    const pts = (data?.points || []).filter(p => p.value != null);
    if (!pts.length) {
      ctx.fillStyle = '#94a3b8';
      ctx.font = '13px Inter, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(data?.note || `No ${this.activeChartTitle()} data available for this period`, width / 2, height / 2);
      return;
    }

    const padTop = 22;
    const padBottom = 30;
    const padLeft = 18;
    const padRight = 64;
    const plotW = Math.max(100, width - padLeft - padRight);
    const plotH = Math.max(100, height - padTop - padBottom);
    const n = pts.length;
    this.lastValLayout = { padLeft, padRight, plotW, n };

    const vals = pts.map(p => Number(p.value));
    const med = data?.median ?? null;
    let minV = Math.min(...vals, ...(med != null ? [med] : []));
    let maxV = Math.max(...vals, ...(med != null ? [med] : []));
    if (maxV - minV < 0.01) {
      minV = Math.max(0, minV - 1);
      maxV = maxV + 1;
    }
    const padV = (maxV - minV) * 0.12;
    minV = Math.max(0, minV - padV);
    maxV = maxV + padV;

    const toX = (i: number) => padLeft + (n > 1 ? (i / (n - 1)) * plotW : plotW / 2);
    const toY = (v: number) => padTop + ((maxV - v) / (maxV - minV)) * plotH;

    // Horizontal grid & right Y-axis labels
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.14)';
    ctx.lineWidth = 1;
    ctx.fillStyle = '#94a3b8';
    ctx.font = '11px monospace';
    ctx.textAlign = 'left';
    const gridRows = 5;
    for (let r = 0; r <= gridRows; r++) {
      const y = padTop + (r / gridRows) * plotH;
      const v = maxV - (r / gridRows) * (maxV - minV);
      ctx.beginPath();
      ctx.moveTo(padLeft, y);
      ctx.lineTo(padLeft + plotW, y);
      ctx.stroke();
      ctx.fillText(this.fmtChartVal(v, 1).replace(/^(.*)$/, '$1'), padLeft + plotW + 6, y + 4);
    }

    // X-axis date ticks
    const tickCount = Math.min(6, n);
    ctx.textAlign = 'center';
    for (let t = 0; t < tickCount; t++) {
      const idx = tickCount > 1 ? Math.round((t / (tickCount - 1)) * (n - 1)) : 0;
      const x = toX(idx);
      const dt = (pts[idx].date || '').slice(0, 7);
      ctx.fillText(dt, x, height - 10);
    }

    // Area fill under line
    const grad = ctx.createLinearGradient(0, padTop, 0, padTop + plotH);
    grad.addColorStop(0, 'rgba(56, 189, 248, 0.28)');
    grad.addColorStop(1, 'rgba(56, 189, 248, 0.01)');
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = toX(i);
      const y = toY(Number(p.value));
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.lineTo(toX(n - 1), padTop + plotH);
    ctx.lineTo(toX(0), padTop + plotH);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // Ratio line
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = toX(i);
      const y = toY(Number(p.value));
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 2;
    ctx.stroke();

    // Median dashed line
    if (med != null) {
      const my = toY(med);
      ctx.save();
      ctx.setLineDash([6, 4]);
      ctx.strokeStyle = '#f59e0b';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(padLeft, my);
      ctx.lineTo(padLeft + plotW, my);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = '#fbbf24';
      ctx.font = 'bold 11px monospace';
      ctx.textAlign = 'left';
      ctx.fillText(`Median ${this.fmtChartVal(med, 1)}`, padLeft + 8, Math.max(padTop + 12, my - 6));
    }

    // Hover crosshair & dot
    const hIdx = this.hoveredSlotIdx();
    if (hIdx != null && hIdx >= 0 && hIdx < n) {
      const hx = toX(hIdx);
      const hy = toY(Number(pts[hIdx].value));
      ctx.save();
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = 'rgba(226, 232, 240, 0.45)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(hx, padTop);
      ctx.lineTo(hx, padTop + plotH);
      ctx.stroke();
      ctx.restore();

      ctx.beginPath();
      ctx.arc(hx, hy, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = '#38bdf8';
      ctx.fill();
      ctx.strokeStyle = '#0f172a';
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  }

  private drawSalesMarginChart(ctx: CanvasRenderingContext2D, width: number, height: number): void {
    const data = this.valuationChartData();
    const pts = (data?.points || []).filter(p => p.sales_cr != null);
    if (!pts.length) {
      ctx.fillStyle = '#94a3b8';
      ctx.font = '13px Inter, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(data?.note || 'Sales & Margin history unavailable for this symbol', width / 2, height / 2);
      return;
    }

    const padTop = 24;
    const padBottom = 34;
    const padLeft = 64;
    const padRight = 56;
    const plotW = Math.max(100, width - padLeft - padRight);
    const plotH = Math.max(100, height - padTop - padBottom);
    const n = pts.length;
    this.lastValLayout = { padLeft, padRight, plotW, n };

    const salesVals = pts.map(p => Number(p.sales_cr || 0));
    const maxSales = Math.max(...salesVals, 1) * 1.18;

    const margins: number[] = [];
    pts.forEach(p => {
      if (p.opm_pct != null) margins.push(p.opm_pct);
      if (p.npm_pct != null) margins.push(p.npm_pct);
    });
    let minM = margins.length ? Math.min(...margins, 0) : 0;
    let maxM = margins.length ? Math.max(...margins, 10) : 30;
    const padM = Math.max(2, (maxM - minM) * 0.15);
    minM -= padM;
    maxM += padM;

    const slotW = plotW / n;
    const barW = Math.max(12, Math.min(54, slotW * 0.56));
    const toBarCenter = (i: number) => padLeft + slotW * i + slotW / 2;
    const toSalesY = (v: number) => padTop + (1 - v / maxSales) * plotH;
    const toMarginY = (m: number) => padTop + ((maxM - m) / (maxM - minM)) * plotH;

    // Grid + Left Y-axis (Sales Cr) + Right Y-axis (Margin %)
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.14)';
    ctx.lineWidth = 1;
    ctx.font = '11px monospace';
    const gridRows = 4;
    for (let r = 0; r <= gridRows; r++) {
      const y = padTop + (r / gridRows) * plotH;
      const sv = maxSales * (1 - r / gridRows);
      const mv = maxM - (r / gridRows) * (maxM - minM);
      ctx.beginPath();
      ctx.moveTo(padLeft, y);
      ctx.lineTo(padLeft + plotW, y);
      ctx.stroke();

      ctx.fillStyle = '#94a3b8';
      ctx.textAlign = 'right';
      ctx.fillText(sv >= 1000 ? `${(sv / 1000).toFixed(1)}k` : sv.toFixed(0), padLeft - 8, y + 4);
      ctx.textAlign = 'left';
      ctx.fillText(`${mv.toFixed(0)}%`, padLeft + plotW + 8, y + 4);
    }

    const hIdx = this.hoveredSlotIdx();

    // Sales bars
    pts.forEach((p, i) => {
      const cx = toBarCenter(i);
      const y = toSalesY(Number(p.sales_cr || 0));
      const h = Math.max(2, padTop + plotH - y);
      ctx.fillStyle = hIdx === i ? 'rgba(99, 102, 241, 0.9)' : 'rgba(99, 102, 241, 0.55)';
      ctx.fillRect(cx - barW / 2, y, barW, h);

      // Period label
      ctx.fillStyle = '#94a3b8';
      ctx.font = '11px monospace';
      ctx.textAlign = 'center';
      ctx.fillText(p.label || (p.date || '').slice(0, 7), cx, height - 12);
    });

    // OPM % line (emerald)
    const opmPts = pts.map((p, i) => ({ i, v: p.opm_pct })).filter(x => x.v != null);
    if (opmPts.length > 0) {
      ctx.beginPath();
      opmPts.forEach((pt, k) => {
        const x = toBarCenter(pt.i);
        const y = toMarginY(Number(pt.v));
        if (k === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = '#10b981';
      ctx.lineWidth = 2.2;
      ctx.stroke();
      opmPts.forEach(pt => {
        ctx.beginPath();
        ctx.arc(toBarCenter(pt.i), toMarginY(Number(pt.v)), 3.5, 0, Math.PI * 2);
        ctx.fillStyle = '#10b981';
        ctx.fill();
      });
    }

    // NPM % dashed line (amber)
    const npmPts = pts.map((p, i) => ({ i, v: p.npm_pct })).filter(x => x.v != null);
    if (npmPts.length > 0) {
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      npmPts.forEach((pt, k) => {
        const x = toBarCenter(pt.i);
        const y = toMarginY(Number(pt.v));
        if (k === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = '#f59e0b';
      ctx.lineWidth = 1.8;
      ctx.stroke();
      ctx.restore();
    }
  }

  onChartMouseMove(e: MouseEvent): void {
    if (!this.canvasRef) return;
    const canvas = this.canvasRef.nativeElement;
    const rect = canvas.getBoundingClientRect();
    const mouseX = e.clientX - rect.left;

    // Valuation & Sales/Margin hover inspection
    if (this.chartMode() !== 'price') {
      const data = this.valuationChartData();
      const pts = data?.points || [];
      const { padLeft, plotW, n } = this.lastValLayout;
      if (!pts.length || n <= 0 || plotW <= 0) return;

      const idx = this.chartMode() === 'sales_margin'
        ? Math.min(n - 1, Math.max(0, Math.floor(((mouseX - padLeft) / plotW) * n)))
        : Math.min(n - 1, Math.max(0, Math.round(((mouseX - padLeft) / plotW) * Math.max(1, n - 1))));

      if (this.hoveredSlotIdx() !== idx) {
        this.hoveredSlotIdx.set(idx);
        this.drawChart();
      }
      const p = pts[idx];
      if (!p) return;

      if (this.chartMode() === 'sales_margin') {
        const salesStr = p.sales_cr != null ? `₹${p.sales_cr.toLocaleString('en-IN')} Cr` : 'N/A';
        const patStr = p.pat_cr != null ? `  |  PAT: ₹${p.pat_cr.toLocaleString('en-IN')} Cr` : '';
        const opmStr = p.opm_pct != null ? `  |  OPM: ${p.opm_pct.toFixed(1)}%` : '';
        const npmStr = p.npm_pct != null ? `  |  NPM: ${p.npm_pct.toFixed(1)}%` : '';
        this.chartTooltip.set(`[${p.label || p.date}]  Sales: ${salesStr}${patStr}${opmStr}${npmStr}`);
      } else {
        const valStr = p.value != null ? this.fmtChartVal(p.value, 2) : 'N/A';
        const priceStr = p.price != null ? `  |  Price: ₹${p.price.toFixed(2)}` : '';
        let detail = '';
        if (p.eps != null) detail = `  |  TTM EPS: ₹${p.eps.toFixed(2)}`;
        else if (p.bvps != null) detail = `  |  BVPS: ₹${p.bvps.toFixed(2)}`;
        else if (p.ev_cr != null && p.ebitda_cr != null) detail = `  |  EV: ₹${p.ev_cr.toLocaleString('en-IN')} Cr  EBITDA: ₹${p.ebitda_cr.toLocaleString('en-IN')} Cr`;
        else if (p.mcap_cr != null && p.sales_cr != null) detail = `  |  MCap: ₹${p.mcap_cr.toLocaleString('en-IN')} Cr  Sales: ₹${p.sales_cr.toLocaleString('en-IN')} Cr`;
        const medStr = data?.median != null ? `  |  Median: ${this.fmtChartVal(data.median, 2)}` : '';
        this.chartTooltip.set(`[${p.date}]  ${this.activeChartTitle()}: ${valStr}${priceStr}${detail}${medStr}`);
      }
      return;
    }

    const candles = this.candles();
    if (!candles || candles.length === 0) return;

    const { padLeft, plotW, n, totalSlots, projBars, lastClose } = this.lastChartLayout;
    if (n <= 0 || plotW <= 0) return;

    const slotIdx = Math.min(totalSlots, Math.max(0, Math.round(((mouseX - padLeft) / plotW) * totalSlots)));
    const prevIdx = this.hoveredSlotIdx();
    if (prevIdx !== slotIdx) {
      this.hoveredSlotIdx.set(slotIdx);
      this.drawChart();
    }

    if (slotIdx < n) {
      const c = candles[slotIdx];
      if (c) {
        const dt = c.date || c.DATE || '';
        const o = c.open ?? c.OPEN_PRICE ?? '';
        const h = c.high ?? c.HIGH_PRICE ?? '';
        const l = c.low ?? c.LOW_PRICE ?? '';
        const cl = c.close ?? c.CLOSE_PRICE ?? '';
        const volNum = Number(c.volume ?? c.VOLUME ?? 0);
        const volStr = volNum > 0 ? this.formatCompactVolume(volNum) : 'N/A';
        const bbu = c.bb_upper ? Number(c.bb_upper).toFixed(2) : 'N/A';
        const bbl = c.bb_lower ? Number(c.bb_lower).toFixed(2) : 'N/A';
        const rsi = c.rsi ? Number(c.rsi).toFixed(1) : 'N/A';

        let emaPart = '';
        if (this.showEmaCrossover()) {
          const m = this.emaMetrics();
          const e5 = m.ema5[slotIdx];
          const e13 = m.ema13[slotIdx];
          const e26 = m.ema26[slotIdx];
          if (e5 != null && e13 != null && e26 != null) {
            emaPart = `  |  EMA5: ${e5.toFixed(1)}  EMA13: ${e13.toFixed(1)}  EMA26: ${e26.toFixed(1)}`;
          }
          const barCrosses = m.crossovers.filter(cr => cr.index === slotIdx);
          if (barCrosses.length > 0) {
            const tags = barCrosses.map(cr => `${cr.type === 'bullish' ? '▲' : '▼'} ${cr.pair} ${cr.type === 'bullish' ? 'Bull' : 'Bear'} Cross`);
            emaPart += `  [${tags.join(', ')}]`;
          }
        }

        this.chartTooltip.set(`[${dt}]  O: ${o}  H: ${h}  L: ${l}  C: ${cl}  Vol: ${volStr}  BB: ${bbl}–${bbu}  RSI: ${rsi}${emaPart}`);
      }
      return;
    }

    const proj = this.showProjection() ? this.activeProjection() : null;
    if (proj && projBars > 0) {
      const t = Math.min(1, Math.max(0, (slotIdx - (n - 1)) / projBars));
      const weekNum = Math.max(1, Math.min(4, Math.ceil(t * 4)));
      const trigFrac = proj.isPreBreakout ? 0.14 : 0.05;
      let estPrice: number;
      if (t <= trigFrac) {
        estPrice = lastClose + (proj.triggerPrice - lastClose) * (t / Math.max(trigFrac, 0.01));
      } else {
        const u = (t - trigFrac) / Math.max(1e-6, 1 - trigFrac);
        estPrice = proj.triggerPrice + (proj.targetPrice - proj.triggerPrice) * u;
      }
      const actWord = proj.direction === 'Bullish' ? 'Buy Above' : 'Breakdown <';
      this.chartTooltip.set(
        `[4W Projection • Week ${weekNum}]  Est: Rs.${estPrice.toFixed(2)}  |  ${actWord}: Rs.${proj.triggerPrice.toFixed(2)}  |  4W Target: Rs.${proj.targetPrice.toFixed(2)} (${proj.upsidePct >= 0 ? '+' : ''}${proj.upsidePct.toFixed(1)}%)  |  SL: Rs.${proj.stopLoss.toFixed(2)}`
      );
    }
  }

  parsePriceNum(val: unknown): number | null {
    if (val === null || val === undefined) return null;
    if (typeof val === 'number') return Number.isFinite(val) && val > 0 ? val : null;
    const cleaned = String(val).replace(/Rs\.?|₹|,/gi, '').trim();
    const num = Number(cleaned);
    return Number.isFinite(num) && num > 0 ? num : null;
  }

  onChartMouseLeave(): void {
    this.chartTooltip.set('');
    if (this.hoveredSlotIdx() !== null) {
      this.hoveredSlotIdx.set(null);
      this.drawChart();
    }
  }
}
