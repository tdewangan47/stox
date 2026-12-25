/**
 * Top 10 Fundamental Picks Banner: Long-term compounders at the right valuation & entry.
 * Direct parity with Jinja fundPicksBanner (Image 2).
 */

import { Component, TemplateRef, ViewChild, computed, effect, signal, untracked } from '@angular/core';
import { CommonModule } from '@angular/common';
import { stocksStore } from '../../core/stores/stocks.store';
import { ApiService } from '../../core/services/api.service';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { StoxStatusBoxComponent } from '../../shared/ui';

interface FundPickRow {
  symbol: string;
  score: number;
  sector: string;
  ltp: number | null;
  peg: string;
  peg_num: number;
  intrinsic_value: string;
  margin_of_safety: number | null;
  valuation: string;
  pct_52w: string;
  pct_52w_num: number;
  inst_flow: string;
  inst_flow_num: number;
  lt_rating: string;
}

interface FundPickBacktest {
  samples: number;
  hit_rate_pct: number | null;
  avg_return_pct: number | null;
  forward_days: number;
}

@Component({
  selector: 'app-fundamental-picks-table',
  standalone: true,
  imports: [CommonModule, StoxGridComponent, StoxStatusBoxComponent],
  template: `
    <div class="stox-banner-wrap">
      <div class="stox-banner-card stox-banner-card--emerald">
        <div class="stox-banner-header">
          <div class="stox-banner-title-block">
            <span class="stox-banner-icon accent-green">🏛️</span>
            <div>
              <div class="stox-banner-heading">Top 10 Fundamental Picks — Right Time to Buy</div>
              <div class="stox-banner-sub">
                Long-term compounders at the right valuation &amp; technical entry &bull; Scored on 8 dimensions &bull; Accumulate in tranches
                @if (backtest(); as bt) {
                  @if (bt.samples > 0 && bt.hit_rate_pct !== null && bt.avg_return_pct !== null) {
                    &bull; Walk-Forward ({{ bt.forward_days }}D): <strong>{{ bt.hit_rate_pct }}%</strong> hit ({{ bt.avg_return_pct >= 0 ? '+' : '' }}{{ bt.avg_return_pct }}% avg, n={{ bt.samples }})
                  }
                }
              </div>
            </div>
          </div>
          <div class="stox-banner-controls">
            <button
              type="button"
              class="stox-banner-toggle stox-banner-toggle--emerald"
              [disabled]="rerunning()"
              (click)="rerunPicks()"
              title="Recompute Fundamental Picks & Walk-Forward Backtest"
            >
              {{ rerunning() ? '↻ Rerunning…' : '↻ Rerun' }}
            </button>
            <button type="button" class="stox-banner-toggle stox-banner-toggle--emerald" (click)="collapsed.update(v => !v)">
              {{ collapsed() ? '▼ Show' : '▲ Hide' }}
            </button>
          </div>
        </div>

        <div class="stox-banner-body" *ngIf="!collapsed()">
          <div class="stox-filter-bar">
            <div class="stox-filter-pills">
              <button type="button" class="stox-filter-pill" [class.active]="valFilter() === 'ALL'" (click)="valFilter.set('ALL')">
                All <span>{{ picks().length }}</span>
              </button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="valFilter() === 'UNDERVALUED'" (click)="valFilter.set('UNDERVALUED')">
                Undervalued
              </button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="valFilter() === 'MOS_POS'" (click)="valFilter.set('MOS_POS')">
                MoS &gt; 0%
              </button>
              <button type="button" class="stox-filter-pill pill-acc" [class.active]="valFilter() === 'GARP'" (click)="valFilter.set('GARP')">
                GARP (PEG ≤ 1.5)
              </button>
            </div>
            <select class="stox-filter-select" [value]="sectorFilter()" (change)="onSectorChange($event)" title="Filter by Sector">
              <option value="ALL">All Sectors</option>
              <option *ngFor="let sec of availableSectors()" [value]="sec">{{ sec }}</option>
            </select>
            <div class="stox-filter-search-wrap">
              <input
                type="text"
                class="stox-filter-search"
                [value]="searchQuery()"
                (input)="onSearchInput($event)"
                placeholder="Filter symbol or sector…"
              />
              <button type="button" class="stox-filter-clear" *ngIf="searchQuery()" (click)="searchQuery.set('')" title="Clear">✕</button>
            </div>
          </div>

          @if (loading() && !picks().length) {
            <stox-status-box tone="loading">Loading Top 10 Fundamental Picks…</stox-status-box>
          } @else if (error() && !picks().length) {
            <stox-status-box tone="error">{{ error() }}</stox-status-box>
          } @else {
            <app-stox-grid
              [data]="filteredPicks()"
              [columns]="gridColumns()"
              emptyText="No fundamental picks match the selected filters."
              (rowClick)="onSelect($event.symbol)"
            ></app-stox-grid>
          }
        </div>
      </div>
    </div>

    <ng-template #fpIdxTpl let-i="index"><span class="col-num">{{ i + 1 }}</span></ng-template>
    <ng-template #fpSymTpl let-p><button class="sym-pill sym-pill--green">{{ p.symbol }} ↗</button></ng-template>
    <ng-template #fpScoreTpl let-p><span class="score-pill" [class.high-score]="p.score >= 75">{{ p.score }}</span></ng-template>
    <ng-template #fpLtpTpl let-p><span class="col-mono">{{ p.ltp != null ? ('Rs. ' + (p.ltp | number:'1.2-2')) : 'N/A' }}</span></ng-template>
    <ng-template #fpPegTpl let-p><span class="col-mono">{{ p.peg }}</span></ng-template>
    <ng-template #fpIvTpl let-p>
      <span class="col-mono">{{ p.intrinsic_value }}</span>
      <small *ngIf="p.margin_of_safety !== null" [class]="p.margin_of_safety >= 0 ? 'accent-green bold' : 'accent-red bold'" style="margin-left: 4px;">
        ({{ p.margin_of_safety > 0 ? '+' : '' }}{{ p.margin_of_safety.toFixed(0) }}%)
      </small>
    </ng-template>
    <ng-template #fpValTpl let-p><span class="val-pill" [class.undervalued]="p.valuation.includes('Undervalued')">{{ p.valuation }}</span></ng-template>
    <ng-template #fp52Tpl let-p><span class="col-mono accent-blue">{{ p.pct_52w }}</span></ng-template>
    <ng-template #fpFlowTpl let-p><span class="accent-green bold">{{ p.inst_flow }}</span></ng-template>
    <ng-template #fpRatTpl let-p><span class="accent-green font-medium">{{ p.lt_rating }}</span></ng-template>
  `,
})
export class FundamentalPicksTableComponent {
  stocksStore = stocksStore;
  collapsed = signal(false);
  loading = signal(true);
  error = signal<string | null>(null);
  rerunning = signal(false);
  backtest = signal<FundPickBacktest | null>(null);
  picks = signal<FundPickRow[]>([]);
  searchQuery = signal<string>('');
  sectorFilter = signal<string>('ALL');
  valFilter = signal<'ALL' | 'UNDERVALUED' | 'MOS_POS' | 'GARP'>('ALL');
  private fetchSeq = 0;

  availableSectors = computed<string[]>(() => {
    const set = new Set<string>();
    for (const p of this.picks()) {
      if (p.sector && p.sector !== '—') set.add(p.sector);
    }
    return Array.from(set).sort();
  });

  filteredPicks = computed<FundPickRow[]>(() => {
    let list = this.picks();
    const vf = this.valFilter();
    const sf = this.sectorFilter();
    const q = this.searchQuery().trim().toLowerCase();

    if (vf === 'UNDERVALUED') {
      list = list.filter(p => p.valuation.toLowerCase().includes('undervalued'));
    } else if (vf === 'MOS_POS') {
      list = list.filter(p => p.margin_of_safety !== null && p.margin_of_safety > 0);
    } else if (vf === 'GARP') {
      list = list.filter(p => p.peg_num > 0 && p.peg_num <= 1.5);
    }
    if (sf !== 'ALL') {
      list = list.filter(p => p.sector === sf);
    }
    if (q) {
      list = list.filter(p => p.symbol.toLowerCase().includes(q) || p.sector.toLowerCase().includes(q));
    }
    return list;
  });

  onSectorChange(e: Event): void {
    this.sectorFilter.set((e.target as HTMLSelectElement).value);
  }

  onSearchInput(e: Event): void {
    this.searchQuery.set((e.target as HTMLInputElement).value);
  }

  @ViewChild('fpIdxTpl', { static: true }) fpIdxTpl!: TemplateRef<any>;
  @ViewChild('fpSymTpl', { static: true }) fpSymTpl!: TemplateRef<any>;
  @ViewChild('fpScoreTpl', { static: true }) fpScoreTpl!: TemplateRef<any>;
  @ViewChild('fpLtpTpl', { static: true }) fpLtpTpl!: TemplateRef<any>;
  @ViewChild('fpPegTpl', { static: true }) fpPegTpl!: TemplateRef<any>;
  @ViewChild('fpIvTpl', { static: true }) fpIvTpl!: TemplateRef<any>;
  @ViewChild('fpValTpl', { static: true }) fpValTpl!: TemplateRef<any>;
  @ViewChild('fp52Tpl', { static: true }) fp52Tpl!: TemplateRef<any>;
  @ViewChild('fpFlowTpl', { static: true }) fpFlowTpl!: TemplateRef<any>;
  @ViewChild('fpRatTpl', { static: true }) fpRatTpl!: TemplateRef<any>;

  gridColumns = computed<StoxGridColumn<FundPickRow>[]>(() => [
    { id: 'idx', header: '#', sortable: false, cellTemplate: this.fpIdxTpl, cellClass: 'col-num' },
    { id: 'symbol', header: 'Symbol', accessorFn: r => r.symbol, cellTemplate: this.fpSymTpl },
    { id: 'score', header: 'Score', accessorFn: r => r.score, cellTemplate: this.fpScoreTpl },
    { id: 'sector', header: 'Sector', accessorFn: r => r.sector, cellClass: 'col-muted' },
    { id: 'ltp', header: 'LTP', accessorFn: r => r.ltp ?? 0, cellTemplate: this.fpLtpTpl, cellClass: 'col-mono' },
    { id: 'peg', header: 'PEG', accessorFn: r => r.peg_num, cellTemplate: this.fpPegTpl, cellClass: 'col-mono' },
    { id: 'intrinsic_value', header: 'Intrinsic Value', accessorFn: r => r.margin_of_safety ?? -999, cellTemplate: this.fpIvTpl, cellClass: 'col-mono' },
    { id: 'valuation', header: 'Valuation', accessorFn: r => r.valuation, cellTemplate: this.fpValTpl },
    { id: 'pct_52w', header: '% From 52W High', accessorFn: r => r.pct_52w_num, cellTemplate: this.fp52Tpl, cellClass: 'col-mono' },
    { id: 'inst_flow', header: 'Inst. Flow', accessorFn: r => r.inst_flow_num, cellTemplate: this.fpFlowTpl },
    { id: 'lt_rating', header: 'LT Rating', accessorFn: r => r.lt_rating, cellTemplate: this.fpRatTpl },
  ]);

  constructor() {
    effect(() => {
      const universe = this.stocksStore.activeUniverse();
      // Re-fetch backend-scored picks only when universe changes (untracked prevents signal feedback loops)
      untracked(() => {
        void this.loadPicks(universe);
      });
    });
  }

  rerunPicks(): void {
    void this.loadPicks(this.stocksStore.activeUniverse(), true);
  }

  private async loadPicks(universe: string, forceRefresh: boolean = false): Promise<void> {
    const seq = ++this.fetchSeq;
    this.error.set(null);
    if (!this.picks().length) {
      this.loading.set(true);
    }
    if (forceRefresh) {
      this.rerunning.set(true);
    }
    try {
      const resp = await ApiService.getFundamentalPicks(universe, forceRefresh);
      if (seq !== this.fetchSeq) return;
      if (resp?.error) {
        this.error.set(String(resp.error));
      }
      this.backtest.set(resp?.backtest && typeof resp.backtest === 'object' ? resp.backtest : null);
      const rawPicks = Array.isArray(resp?.picks) ? resp.picks : [];
      this.picks.set(rawPicks.map((p: any): FundPickRow => {
        const ltp = typeof p.last_price === 'number' && Number.isFinite(p.last_price) && p.last_price > 0
          ? p.last_price
          : null;
        const pegNum = typeof p.peg === 'number' && Number.isFinite(p.peg) ? p.peg : 999;
        const pegVal = typeof p.peg === 'number' && Number.isFinite(p.peg)
          ? `${p.peg.toFixed(2)}x`
          : 'N/A';
        const ivVal = typeof p.intrinsic_value === 'number' && Number.isFinite(p.intrinsic_value) && p.intrinsic_value > 0
          ? `Rs. ${p.intrinsic_value.toFixed(2)}`
          : 'N/A';
        const mosVal = typeof p.margin_of_safety_pct === 'number' && Number.isFinite(p.margin_of_safety_pct)
          ? p.margin_of_safety_pct
          : null;
        const pct52Num = typeof p.pct52w === 'number' && Number.isFinite(p.pct52w) ? p.pct52w : -999;
        const pct52 = typeof p.pct52w === 'number' && Number.isFinite(p.pct52w)
          ? `${p.pct52w > 0 ? '+' : ''}${p.pct52w.toFixed(1)}%`
          : '—';
        const flowNum = typeof p.ud_ratio === 'number' && Number.isFinite(p.ud_ratio) ? p.ud_ratio : -999;
        const flow = typeof p.ud_ratio === 'number' && Number.isFinite(p.ud_ratio)
          ? `${p.ud_ratio.toFixed(2)}x`
          : '—';
        return {
          symbol: String(p.sym || ''),
          score: Number(p.score ?? 0),
          sector: String(p.sector || '—'),
          ltp,
          peg: pegVal,
          peg_num: pegNum,
          intrinsic_value: ivVal,
          margin_of_safety: mosVal,
          valuation: String(p.valuation || 'N/A'),
          pct_52w: pct52,
          pct_52w_num: pct52Num,
          inst_flow: flow,
          inst_flow_num: flowNum,
          lt_rating: String(p.lt_verdict || '—'),
        };
      }));
    } catch (err: any) {
      if (seq !== this.fetchSeq) return;
      console.error('[FundamentalPicks] Failed to load picks:', err);
      this.error.set(err?.message || 'Failed to load fundamental picks.');
      this.picks.set([]);
    } finally {
      if (seq === this.fetchSeq) {
        this.loading.set(false);
        this.rerunning.set(false);
      }
    }
  }

  onSelect(symbol: string): void {
    stocksStore.selectSymbol(symbol);
  }
}
