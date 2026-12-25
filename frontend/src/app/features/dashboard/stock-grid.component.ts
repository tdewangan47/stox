/**
 * Stock grid: supports toggling purely on the client between Cards View (4-column layout)
 * and compact Table View across all 3 symbol universes (Curated Watchlist, Nifty 100, Midcap 100).
 */

import { Component, Output, EventEmitter, TemplateRef, ViewChild, HostListener, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ScrollingModule } from '@angular/cdk/scrolling';
import { Stock } from '../../core/models/stock.model';
import { stocksStore, HorizonStrategy } from '../../core/stores/stocks.store';
import { StockCardComponent } from './stock-card.component';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { PatternGlyphComponent } from '../../shared/ui/pattern-glyph.component';

export type GridViewMode = 'cards' | 'table';

interface StockTableRow {
  stock: Stock;
  ltp: number | null;
  pattern: string;
  patternCategory: string;
  catClass: string;
  verdict: string;
  mlWinProb: number | null;
  mlTier: string;
  target: number | null;
  stopLoss: number | null;
  upsidePct: number | null;
  riskReward: number | null;
  direction: 'Bullish' | 'Bearish' | 'Neutral';
  sparkPoints: string;
}

const VIEW_STORAGE_KEY = 'stox_grid_view_mode';

function readStoredViewMode(): GridViewMode {
  try {
    return localStorage.getItem(VIEW_STORAGE_KEY) === 'table' ? 'table' : 'cards';
  } catch {
    return 'cards';
  }
}

function parsePriceNum(val: unknown): number | null {
  if (typeof val === 'number' && Number.isFinite(val)) return val;
  if (val == null) return null;
  const m = String(val).replace(/,/g, '').match(/([0-9]+(?:\.[0-9]+)?)/);
  return m ? parseFloat(m[1]) : null;
}

function parseRiskReward(raw: unknown, ltp: number | null, target: number | null, sl: number | null): number | null {
  if (typeof raw === 'string' && raw.includes(':')) {
    const rhs = parseFloat(raw.split(':')[1]);
    if (Number.isFinite(rhs) && rhs > 0) return rhs;
  }
  if (ltp && target && sl && ltp > sl && target > ltp) {
    return (target - ltp) / (ltp - sl);
  }
  return null;
}

function categorizePattern(p: string): { label: string; css: string } {
  const s = p.toLowerCase();
  if (s.includes('cross') || s.includes('moving average')) return { label: 'Moving Average', css: 'ma' };
  if (s.includes('saucer') || s.includes('cup') || s.includes('rounding')) return { label: 'Accumulation', css: 'accumulation' };
  if (s.includes('head') || s.includes('shoulder') || s.includes('wyckoff') || s.includes('double')) return { label: 'Reversal', css: 'reversal' };
  if (s.includes('flag') || s.includes('pennant') || s.includes('triangle') || s.includes('squeeze')) return { label: 'Breakout', css: 'breakout' };
  if (s.includes('star') || s.includes('engulf') || s.includes('candle')) return { label: 'Candlestick', css: 'candlestick' };
  return { label: 'Classical Chart', css: 'other' };
}

function buildSparkPoints(prices: number[] | undefined): string {
  if (!prices || prices.length < 2) return '';
  const min = Math.min(...prices);
  const max = Math.max(...prices);
  const range = max - min || 1;
  const W = 60, H = 22;
  return prices.map((p, i) => {
    const x = (i / (prices.length - 1)) * W;
    const y = H - ((p - min) / range) * H;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
}

@Component({
  selector: 'app-stock-grid',
  standalone: true,
  imports: [CommonModule, ScrollingModule, StockCardComponent, StoxGridComponent, PatternGlyphComponent],
  template: `
    <!-- Horizon Strategy Filter Bar + Pure-UI Cards/Table View Switcher -->
    <div class="horizon-filter-bar">
      <div class="filter-tabs-left">
        <button
          class="filter-tab"
          [class.active]="stocksStore.horizonStrategy() === 'ALL'"
          (click)="setStrategy('ALL')">
          🌐 {{ allLabel() }}
          <span class="count-pill">{{ stocksStore.horizonCounts().all }}</span>
        </button>

        <button
          class="filter-tab"
          [class.active]="stocksStore.horizonStrategy() === 'SHORT'"
          (click)="setStrategy('SHORT')">
          ⚡ Short-Term Swing
          <span class="count-pill">{{ stocksStore.horizonCounts().short }}</span>
        </button>

        <button
          class="filter-tab"
          [class.active]="stocksStore.horizonStrategy() === 'LONG'"
          (click)="setStrategy('LONG')">
          🏛 Long-Term Wealth
          <span class="count-pill count-wealth">{{ stocksStore.horizonCounts().long }}</span>
        </button>
      </div>

      <div class="view-mode-toggle" role="group" aria-label="View Mode">
        <button
          class="view-btn"
          [class.active]="viewMode() === 'cards'"
          (click)="setViewMode('cards')"
          title="Detailed Card View">
          🃏 Cards
        </button>
        <button
          class="view-btn"
          [class.active]="viewMode() === 'table'"
          (click)="setViewMode('table')"
          title="Compact Screener Table View">
          📋 Table
        </button>
      </div>
    </div>

    <!-- Relevant Grid Filters (Separate BUY & ACCUMULATE, Sector, Pattern Category, R:R, Search) -->
    <div class="stox-filter-bar">
      <div class="stox-filter-pills">
        <button type="button" class="stox-filter-pill" [class.active]="verdictFilter() === 'ALL'" (click)="verdictFilter.set('ALL')">
          All <span>{{ verdictTabCounts().all }}</span>
        </button>
        <button type="button" class="stox-filter-pill pill-buy" [class.active]="verdictFilter() === 'BUY'" (click)="verdictFilter.set('BUY')">
          BUY <span>{{ verdictTabCounts().buy }}</span>
        </button>
        <button type="button" class="stox-filter-pill pill-acc" [class.active]="verdictFilter() === 'ACCUMULATE'" (click)="verdictFilter.set('ACCUMULATE')">
          ACCUMULATE <span>{{ verdictTabCounts().accumulate }}</span>
        </button>
        <button type="button" class="stox-filter-pill pill-hold" [class.active]="verdictFilter() === 'HOLD'" (click)="verdictFilter.set('HOLD')">
          HOLD <span>{{ verdictTabCounts().hold }}</span>
        </button>
        <button type="button" class="stox-filter-pill pill-sell" [class.active]="verdictFilter() === 'SELL'" (click)="verdictFilter.set('SELL')">
          SELL <span>{{ verdictTabCounts().sell }}</span>
        </button>
      </div>

      <select class="stox-filter-select" [value]="sectorFilter()" (change)="onSectorChange($event)" title="Filter by Sector">
        <option value="ALL">All Sectors</option>
        <option *ngFor="let sec of availableSectors()" [value]="sec">{{ sec }}</option>
      </select>

      <select class="stox-filter-select" [value]="patternCatFilter()" (change)="onPatternCatChange($event)" title="Filter by Pattern Type">
        <option value="ALL">All Patterns</option>
        <option value="Breakout">Breakout</option>
        <option value="Accumulation">Accumulation</option>
        <option value="Reversal">Reversal</option>
        <option value="Moving Average">Moving Average</option>
        <option value="Candlestick">Candlestick</option>
        <option value="Classical Chart">Classical Chart</option>
      </select>

      <button type="button" class="stox-filter-pill pill-buy" [class.active]="highRrOnly()" (click)="highRrOnly.update(v => !v)" title="Show only setups with Risk:Reward >= 2.0x">
        R:R ≥ 2x
      </button>

      <select class="stox-filter-select" [value]="mlFilter()" (change)="onMlFilterChange($event)" title="Filter by Calibrated ML Win Probability">
        <option value="ALL">🤖 All ML</option>
        <option value="HAS_ML">🤖 Has ML ({{ mlCount() }})</option>
        <option value="ML_55">🤖 ML ≥ 55%</option>
        <option value="ML_65">🤖 ML ≥ 65%</option>
      </select>

      <button type="button" class="stox-filter-reset" *ngIf="hasActiveGridFilters()" (click)="resetGridFilters()">
        Reset
      </button>

      <div class="stox-filter-search-wrap">
        <input
          type="text"
          class="stox-filter-search"
          [value]="searchQuery()"
          (input)="onSearchInput($event)"
          placeholder="Filter symbol, sector, pattern…"
        />
        <button type="button" class="stox-filter-clear" *ngIf="searchQuery()" (click)="searchQuery.set('')" title="Clear">✕</button>
      </div>
    </div>

    <div class="grid-loading-banner" *ngIf="stocksStore.loading()">
      <span class="spinner">⏳</span>
      <span>Loading {{ loadingLabel() }}...</span>
    </div>

    <div class="grid-error-banner" *ngIf="stocksStore.error() as err">
      <span>⚠️ {{ err }}</span>
      <button class="retry-btn" (click)="stocksStore.loadUniverse(stocksStore.activeUniverse())">Retry</button>
    </div>

    <!-- CARDS VIEW (Virtualized so 2,400+ cards never mount all at once) -->
    @if (viewMode() === 'cards') {
      @if (displayedStocks().length === 0) {
        <div class="no-stocks">No stocks found matching the selected filter criteria</div>
      } @else {
        <cdk-virtual-scroll-viewport
          class="stock-grid-viewport"
          [itemSize]="320"
          [minBufferPx]="640"
          [maxBufferPx]="1280"
        >
          <div
            class="stock-grid-row"
            *cdkVirtualFor="let row of cardRows(); trackBy: trackRow"
            [style.grid-template-columns]="'repeat(' + colsPerRow() + ', minmax(0, 1fr))'"
          >
            @for (stock of row; track stock.symbol) {
              <app-stock-card
                [stock]="stock"
                (cardClick)="onStockSelect($event)">
              </app-stock-card>
            }
          </div>
        </cdk-virtual-scroll-viewport>
      }
    } @else {
      <!-- TABLE VIEW (Compact Screener Layout) -->
      <div class="grid-table-pad">
        <app-stox-grid
          [data]="tableRows()"
          [columns]="gridColumns()"
          [defaultSort]="[{ id: 'upsidePct', desc: true }]"
          [rowClass]="rowClassFn"
          [rowSymbolFn]="rowSymbolFn"
          emptyText="No stocks found matching the selected filter criteria"
          (rowClick)="onStockSelect($event.stock)"
        ></app-stox-grid>
      </div>
    }

    <ng-template #sgIdxTpl let-i="index"><span class="rank-num">{{ i + 1 }}</span></ng-template>
    <ng-template #sgSymTpl let-row>
      <div class="symbol-block">
        <span class="symbol-ticker">{{ row.stock.symbol }}</span>
        <span class="dir-dot" [class.bull]="row.direction === 'Bullish'" [class.bear]="row.direction === 'Bearish'">
          {{ row.direction === 'Bullish' ? '▲' : (row.direction === 'Bearish' ? '▼' : '•') }}
        </span>
      </div>
    </ng-template>
    <ng-template #sgNameTpl let-row>
      <div class="name-block">
        <span class="stock-name">{{ row.stock.name }}</span>
        <span class="stock-sector">{{ row.stock.sector }}</span>
      </div>
    </ng-template>
    <ng-template #sgLtpTpl let-row>
      <span class="ltp-val" *ngIf="row.ltp !== null">₹{{ row.ltp | number:'1.2-2' }}</span>
      <span class="na-val" *ngIf="row.ltp === null">—</span>
    </ng-template>
    <ng-template #sgPatTpl let-row>
      <div style="display:flex;align-items:center;gap:9px;">
        <app-pattern-glyph *ngIf="row.pattern && row.pattern !== '—' && row.pattern !== 'None'" [pattern]="row.pattern" [width]="38" [height]="26"></app-pattern-glyph>
        <div class="pattern-block" style="align-items: flex-start;">
          <span class="pattern-name">{{ row.pattern }}</span>
          <span class="category-badge" [class]="'cat-' + row.catClass">{{ row.patternCategory }}</span>
        </div>
      </div>
    </ng-template>
    <ng-template #sgVerdTpl let-row>
      <span class="verdict-badge" [class]="'verdict-' + row.verdict">{{ row.verdict }}</span>
    </ng-template>
    <ng-template #sgMlTpl let-row>
      <span
        class="score-pill"
        *ngIf="row.mlWinProb !== null"
        [class.high-score]="row.mlWinProb >= 65"
        [title]="'ML 15D Swing Win Probability (' + (row.mlTier || 'ML') + ')'"
      >
        {{ row.mlWinProb | number:'1.0-0' }}%
      </span>
      <span class="na-val" *ngIf="row.mlWinProb === null">—</span>
    </ng-template>
    <ng-template #sgTgtTpl let-row>
      <span class="target-val" *ngIf="row.target !== null">₹{{ row.target | number:'1.2-2' }}</span>
      <span class="na-val" *ngIf="row.target === null">—</span>
    </ng-template>
    <ng-template #sgSlTpl let-row>
      <span class="sl-val" *ngIf="row.stopLoss !== null">₹{{ row.stopLoss | number:'1.2-2' }}</span>
      <span class="na-val" *ngIf="row.stopLoss === null">—</span>
    </ng-template>
    <ng-template #sgUpTpl let-row>
      <span
        class="upside-val"
        *ngIf="row.upsidePct !== null"
        [class.positive]="row.upsidePct > 0"
        [class.negative]="row.upsidePct < 0">
        {{ row.upsidePct > 0 ? '+' : '' }}{{ row.upsidePct | number:'1.1-1' }}%
      </span>
      <span class="na-val" *ngIf="row.upsidePct === null">—</span>
    </ng-template>
    <ng-template #sgRrTpl let-row>
      <span class="rr-val" *ngIf="row.riskReward !== null" [class.good-rr]="row.riskReward >= 2">
        {{ row.riskReward | number:'1.1-1' }}x
      </span>
      <span class="na-val" *ngIf="row.riskReward === null">—</span>
    </ng-template>
    <ng-template #sgSparkTpl let-row>
      <svg class="mini-spark" viewBox="0 0 60 24" preserveAspectRatio="none" *ngIf="row.sparkPoints">
        <polyline
          [attr.points]="row.sparkPoints"
          fill="none"
          [attr.stroke]="row.direction === 'Bearish' ? '#ef4444' : '#10b981'"
          stroke-width="1.5"
          stroke-linecap="round"
          stroke-linejoin="round" />
      </svg>
    </ng-template>
  `,
  styles: [`
    .horizon-filter-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      padding: 16px 16px 0 16px;
      flex-wrap: wrap;
    }

    .filter-tabs-left {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
    }

    .filter-tab {
      background: rgba(30, 41, 59, 0.6);
      border: 1px solid rgba(255, 255, 255, 0.08);
      color: #94a3b8;
      padding: 8px 16px;
      border-radius: 10px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 8px;
      transition: all 0.2s ease;
    }

    .filter-tab:hover {
      background: rgba(56, 189, 248, 0.1);
      color: #38bdf8;
      border-color: rgba(56, 189, 248, 0.3);
    }

    .filter-tab.active {
      background: rgba(56, 189, 248, 0.18);
      color: #38bdf8;
      border-color: #38bdf8;
      box-shadow: 0 0 14px rgba(56, 189, 248, 0.25);
    }

    .count-pill {
      background: rgba(255, 255, 255, 0.08);
      padding: 2px 8px;
      border-radius: 12px;
      font-size: 11px;
      font-weight: 700;
    }

    .count-wealth {
      background: rgba(16, 185, 129, 0.2);
      color: #34d399;
    }

    .view-mode-toggle {
      display: inline-flex;
      background: rgba(15, 23, 42, 0.75);
      border: 1px solid rgba(255, 255, 255, 0.1);
      border-radius: 10px;
      padding: 3px;
      gap: 3px;
    }

    .view-btn {
      background: transparent;
      border: none;
      color: #94a3b8;
      padding: 6px 12px;
      border-radius: 7px;
      font-size: 12.5px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.18s ease;
    }

    .view-btn:hover {
      color: #e2e8f0;
    }

    .view-btn.active {
      background: rgba(56, 189, 248, 0.2);
      color: #38bdf8;
      box-shadow: inset 0 0 0 1px rgba(56, 189, 248, 0.35);
    }

    .stock-grid-viewport {
      height: calc(100vh - 240px);
      min-height: 540px;
      width: 100%;
      padding-top: 16px;
      box-sizing: border-box;
    }

    .stock-grid-row {
      display: grid;
      gap: 16px;
      width: 100%;
      padding: 0 16px 16px;
      box-sizing: border-box;
      align-items: stretch;
    }

    .grid-table-pad {
      padding: 16px;
    }

    .grid-loading-banner {
      margin: 14px 16px 0 16px;
      padding: 12px 16px;
      border-radius: 10px;
      background: rgba(56, 189, 248, 0.12);
      border: 1px solid rgba(56, 189, 248, 0.3);
      color: #38bdf8;
      font-size: 13px;
      font-weight: 600;
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .grid-error-banner {
      margin: 14px 16px 0 16px;
      padding: 12px 16px;
      border-radius: 10px;
      background: rgba(239, 68, 68, 0.12);
      border: 1px solid rgba(239, 68, 68, 0.35);
      color: #f87171;
      font-size: 13px;
      font-weight: 600;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }

    .retry-btn {
      background: rgba(239, 68, 68, 0.2);
      border: 1px solid rgba(239, 68, 68, 0.45);
      color: #fecaca;
      padding: 5px 12px;
      border-radius: 6px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }

    .retry-btn:hover {
      background: rgba(239, 68, 68, 0.35);
    }

    @media (max-width: 1024px) {
      .stock-grid {
        grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
        gap: 12px;
      }
      .col-name, .col-sparkline { display: none; }
    }

    @media (max-width: 768px) {
      .stock-grid {
        grid-template-columns: 1fr;
        gap: 12px;
      }
      .col-rr, .col-target, .col-sl { display: none; }
    }

    .no-stocks {
      grid-column: 1 / -1;
      text-align: center;
      color: var(--text-muted);
      padding: 40px 20px;
      font-size: 14px;
    }
  `]
})
export class StockGridComponent {
  @Output() selectStock = new EventEmitter<Stock>();

  stocksStore = stocksStore;
  viewMode = signal<GridViewMode>(readStoredViewMode());
  colsPerRow = signal<number>(StockGridComponent.computeCols(typeof window !== 'undefined' ? window.innerWidth : 1440));
  verdictFilter = signal<'ALL' | 'BUY' | 'ACCUMULATE' | 'HOLD' | 'SELL'>('ALL');
  sectorFilter = signal<string>('ALL');
  patternCatFilter = signal<string>('ALL');
  searchQuery = signal<string>('');
  highRrOnly = signal<boolean>(false);
  mlFilter = signal<'ALL' | 'HAS_ML' | 'ML_55' | 'ML_65'>('ALL');

  private static computeCols(width: number): number {
    if (width >= 1400) return 4;
    if (width >= 1024) return 3;
    if (width >= 680) return 2;
    return 1;
  }

  @HostListener('window:resize')
  onWindowResize(): void {
    const next = StockGridComponent.computeCols(window.innerWidth);
    if (next !== this.colsPerRow()) {
      this.colsPerRow.set(next);
    }
  }

  cardRows = computed<Stock[][]>(() => {
    const items = this.displayedStocks();
    const cols = Math.max(1, this.colsPerRow());
    const rows: Stock[][] = [];
    for (let i = 0; i < items.length; i += cols) {
      rows.push(items.slice(i, i + cols));
    }
    return rows;
  });

  trackRow = (_idx: number, row: Stock[]): string => row.map(s => s.symbol).join('|');

  availableSectors = computed<string[]>(() => {
    const set = new Set<string>();
    for (const s of this.stocksStore.filteredStocks()) {
      if (s.sector) set.add(s.sector);
    }
    return Array.from(set).sort();
  });

  verdictTabCounts = computed(() => {
    const list = this.stocksStore.filteredStocks();
    let buy = 0, accumulate = 0, hold = 0, sell = 0;
    for (const s of list) {
      const v = (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().trim();
      if (v === 'BUY' || (v.includes('BUY') && !v.includes('ACCUMULATE'))) buy++;
      else if (v.includes('ACCUMULATE')) accumulate++;
      else if (v.includes('HOLD')) hold++;
      else if (v.includes('SELL') || v.includes('REDUCE')) sell++;
    }
    return { all: list.length, buy, accumulate, hold, sell };
  });

  mlCount = computed<number>(() => {
    let n = 0;
    for (const s of this.stocksStore.filteredStocks()) {
      const p = s.synth_output?.structured_signal?.ml_win_prob;
      if (typeof p === 'number' && Number.isFinite(p)) n++;
    }
    return n;
  });

  hasActiveGridFilters = computed(() =>
    this.verdictFilter() !== 'ALL' ||
    this.sectorFilter() !== 'ALL' ||
    this.patternCatFilter() !== 'ALL' ||
    this.searchQuery().trim().length > 0 ||
    this.highRrOnly() ||
    this.mlFilter() !== 'ALL'
  );

  displayedStocks = computed<Stock[]>(() => {
    let list = this.stocksStore.filteredStocks();
    const vf = this.verdictFilter();
    const sf = this.sectorFilter();
    const pf = this.patternCatFilter();
    const q = this.searchQuery().trim().toLowerCase();
    const rrOnly = this.highRrOnly();
    const mlf = this.mlFilter();

    if (vf !== 'ALL') {
      list = list.filter(s => {
        const v = (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().trim();
        if (vf === 'BUY') return v === 'BUY' || (v.includes('BUY') && !v.includes('ACCUMULATE'));
        if (vf === 'ACCUMULATE') return v.includes('ACCUMULATE');
        if (vf === 'HOLD') return v.includes('HOLD');
        return v.includes('SELL') || v.includes('REDUCE');
      });
    }
    if (sf !== 'ALL') {
      list = list.filter(s => s.sector === sf);
    }
    if (pf !== 'ALL') {
      list = list.filter(s => {
        const pat = s.synth_output?.structured_signal?.chart_patterns || s.patterns?.[0]?.name || 'Consolidation Range';
        return categorizePattern(pat).label === pf;
      });
    }
    if (rrOnly) {
      list = list.filter(s => {
        const sig = s.synth_output?.structured_signal;
        const ltp = s.price_info?.price ?? null;
        const tgt = parsePriceNum(sig?.when_to_sell_target ?? sig?.target_num);
        const sl = parsePriceNum(sig?.stop_loss ?? sig?.stop_num);
        const rr = parseRiskReward(sig?.risk_reward_ratio, ltp, tgt, sl);
        return rr !== null && rr >= 2.0;
      });
    }
    if (mlf !== 'ALL') {
      list = list.filter(s => {
        const p = s.synth_output?.structured_signal?.ml_win_prob;
        if (typeof p !== 'number' || !Number.isFinite(p)) return false;
        if (mlf === 'ML_65') return p >= 65;
        if (mlf === 'ML_55') return p >= 55;
        return true;
      });
    }
    if (q) {
      list = list.filter(s => {
        const pat = (s.synth_output?.structured_signal?.chart_patterns || s.patterns?.[0]?.name || '').toLowerCase();
        return s.symbol.toLowerCase().includes(q) || s.name.toLowerCase().includes(q) || (s.sector || '').toLowerCase().includes(q) || pat.includes(q);
      });
    }
    return list;
  });

  @ViewChild('sgIdxTpl', { static: true }) sgIdxTpl!: TemplateRef<any>;
  @ViewChild('sgSymTpl', { static: true }) sgSymTpl!: TemplateRef<any>;
  @ViewChild('sgNameTpl', { static: true }) sgNameTpl!: TemplateRef<any>;
  @ViewChild('sgLtpTpl', { static: true }) sgLtpTpl!: TemplateRef<any>;
  @ViewChild('sgPatTpl', { static: true }) sgPatTpl!: TemplateRef<any>;
  @ViewChild('sgVerdTpl', { static: true }) sgVerdTpl!: TemplateRef<any>;
  @ViewChild('sgMlTpl', { static: true }) sgMlTpl!: TemplateRef<any>;
  @ViewChild('sgTgtTpl', { static: true }) sgTgtTpl!: TemplateRef<any>;
  @ViewChild('sgSlTpl', { static: true }) sgSlTpl!: TemplateRef<any>;
  @ViewChild('sgUpTpl', { static: true }) sgUpTpl!: TemplateRef<any>;
  @ViewChild('sgRrTpl', { static: true }) sgRrTpl!: TemplateRef<any>;
  @ViewChild('sgSparkTpl', { static: true }) sgSparkTpl!: TemplateRef<any>;

  rowClassFn = (r: StockTableRow) =>
    r.direction === 'Bullish' ? 'row-bullish' : (r.direction === 'Bearish' ? 'row-bearish' : '');

  rowSymbolFn = (r: StockTableRow) => r.stock.symbol;

  gridColumns = computed<StoxGridColumn<StockTableRow>[]>(() => [
    { id: 'idx', header: '#', sortable: false, cellTemplate: this.sgIdxTpl, headerClass: 'col-num', cellClass: 'col-num' },
    { id: 'symbol', header: 'Symbol', accessorFn: r => r.stock.symbol, cellTemplate: this.sgSymTpl },
    { id: 'name', header: 'Name / Sector', accessorFn: r => r.stock.name, cellTemplate: this.sgNameTpl, headerClass: 'col-name', cellClass: 'col-name' },
    { id: 'ltp', header: 'LTP', accessorFn: r => r.ltp ?? -Infinity, cellTemplate: this.sgLtpTpl, cellClass: 'col-mono' },
    { id: 'pattern', header: 'Pattern', accessorFn: r => r.pattern, cellTemplate: this.sgPatTpl },
    { id: 'verdict', header: 'Verdict', accessorFn: r => r.verdict, cellTemplate: this.sgVerdTpl },
    { id: 'ml', header: '🤖 ML', accessorFn: r => r.mlWinProb ?? -Infinity, cellTemplate: this.sgMlTpl, cellClass: 'col-mono' },
    { id: 'target', header: 'Target', accessorFn: r => r.target ?? -Infinity, cellTemplate: this.sgTgtTpl, headerClass: 'col-target', cellClass: 'col-target col-mono' },
    { id: 'stopLoss', header: 'Stop Loss', accessorFn: r => r.stopLoss ?? -Infinity, cellTemplate: this.sgSlTpl, headerClass: 'col-sl', cellClass: 'col-sl col-mono' },
    { id: 'upsidePct', header: 'Upside%', accessorFn: r => r.upsidePct ?? -Infinity, cellTemplate: this.sgUpTpl, cellClass: 'col-mono' },
    { id: 'riskReward', header: 'R:R', accessorFn: r => r.riskReward ?? -Infinity, cellTemplate: this.sgRrTpl, headerClass: 'col-rr', cellClass: 'col-rr col-mono' },
    { id: 'sparkline', header: 'Trend', sortable: false, cellTemplate: this.sgSparkTpl, headerClass: 'col-sparkline', cellClass: 'col-sparkline' },
  ]);

  tableRows = computed<StockTableRow[]>(() => {
    return this.displayedStocks().map(stock => {
      const sig = stock.synth_output?.structured_signal;
      const ltp = stock.price_info?.price ?? null;
      const verdict = sig?.action_verdict ?? (stock.queue_status === 'in_progress' ? 'RUNNING' : 'PENDING');
      const pattern = sig?.chart_patterns || stock.patterns?.[0]?.name || 'Consolidation Range';
      const cat = categorizePattern(pattern);
      const target = parsePriceNum(sig?.when_to_sell_target ?? sig?.target_num);
      const stopLoss = parsePriceNum(sig?.stop_loss ?? sig?.stop_num);
      const upsidePct = (ltp && target && ltp > 0) ? ((target - ltp) / ltp) * 100 : null;
      const riskReward = parseRiskReward(sig?.risk_reward_ratio, ltp, target, stopLoss);
      const rawMl = sig?.ml_win_prob;
      const mlWinProb = (typeof rawMl === 'number' && Number.isFinite(rawMl)) ? rawMl : null;
      const mlTier = String(sig?.ml_tier || '');
      const direction: 'Bullish' | 'Bearish' | 'Neutral' =
        verdict === 'BUY' || verdict === 'ACCUMULATE' || (upsidePct !== null && upsidePct > 0)
          ? 'Bullish'
          : (verdict === 'SELL' || (upsidePct !== null && upsidePct < 0) ? 'Bearish' : 'Neutral');

      return {
        stock,
        ltp,
        pattern,
        patternCategory: cat.label,
        catClass: cat.css,
        verdict,
        mlWinProb,
        mlTier,
        target,
        stopLoss,
        upsidePct,
        riskReward,
        direction,
        sparkPoints: buildSparkPoints(stock.sparkline),
      };
    });
  });

  allLabel(): string {
    const u = this.stocksStore.activeUniverse();
    if (u === 'all_nse') return 'All Nifty 100';
    if (u === 'midcap250') return 'All Midcap 100';
    return 'All Watchlist';
  }

  loadingLabel(): string {
    const u = this.stocksStore.activeUniverse();
    if (u === 'all_nse') return 'Nifty 100 (100 stocks)';
    if (u === 'midcap250') return 'Midcap 100 (100 stocks)';
    return 'Curated Watchlist';
  }

  setViewMode(mode: GridViewMode): void {
    this.viewMode.set(mode);
    try {
      localStorage.setItem(VIEW_STORAGE_KEY, mode);
    } catch {}
  }

  setStrategy(strategy: HorizonStrategy): void {
    stocksStore.setHorizonStrategy(strategy);
  }

  onSectorChange(e: Event): void {
    this.sectorFilter.set((e.target as HTMLSelectElement).value);
  }

  onPatternCatChange(e: Event): void {
    this.patternCatFilter.set((e.target as HTMLSelectElement).value);
  }

  onMlFilterChange(e: Event): void {
    const val = (e.target as HTMLSelectElement).value;
    if (val === 'HAS_ML' || val === 'ML_55' || val === 'ML_65') {
      this.mlFilter.set(val);
    } else {
      this.mlFilter.set('ALL');
    }
  }

  onSearchInput(e: Event): void {
    this.searchQuery.set((e.target as HTMLInputElement).value);
  }

  resetGridFilters(): void {
    this.verdictFilter.set('ALL');
    this.sectorFilter.set('ALL');
    this.patternCatFilter.set('ALL');
    this.searchQuery.set('');
    this.highRrOnly.set(false);
    this.mlFilter.set('ALL');
  }

  onStockSelect(stock: Stock): void {
    this.selectStock.emit(stock);
  }
}
