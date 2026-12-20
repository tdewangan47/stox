/**
 * 2:00 PM Next-Day Momentum (BTST — Buy Today, Sell Tomorrow) Table.
 *
 * Scans for stocks showing strong afternoon buying pressure (high CLV, volume surge,
 * Stage-2/EMA20 alignment) designed to run at 2:00 PM IST for next-day continuation.
 * Strictly Read-Only Advisory — no order placement or automated execution.
 */

import { Component, OnInit, OnDestroy, TemplateRef, ViewChild, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ApiService, BtstPick, BtstResponse } from '../../core/services/api.service';
import { stocksStore } from '../../core/stores/stocks.store';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { STOX_UI_COMPONENTS } from '../../shared/ui';

@Component({
  selector: 'app-btst-2pm-table',
  standalone: true,
  imports: [CommonModule, StoxGridComponent, ...STOX_UI_COMPONENTS],
  template: `
    <div class="stox-banner-wrap">
      <div class="stox-banner-card">
        <div class="stox-banner-header">
          <div class="stox-banner-title-block">
            <span class="stox-banner-icon accent-sky">🕑</span>
            <div>
              <div class="stox-banner-heading">2:00 PM Next-Day Momentum Scanner (BTST / Pre-Open Picks)</div>
              <div class="stox-banner-sub">
                @if (data(); as d) {
                  <span>{{ d.window_label }} &bull; As of {{ d.as_of_date }} ({{ d.scan_time_ist }}) &bull; {{ d.buy_count }} BTST Buy / {{ d.qualified_count }} Qualified of {{ d.scanned_count }}</span>
                } @else {
                  <span>High-CLV afternoon strength + volume surge + trend alignment for next-session continuation</span>
                }
              </div>
            </div>
          </div>

          <div class="stox-banner-controls">
            <select
              class="stox-banner-select"
              [value]="universe()"
              (change)="onUniverseChange($event)"
              title="Select stock universe"
            >
              <option value="all_nse">All NSE (2,400+)</option>
              <option value="midcap250">Midcap 250 + Curated</option>
              <option value="largecap">Large Cap (Nifty 100)</option>
              <option value="curated">Curated Watchlist</option>
            </select>

            <button
              type="button"
              class="stox-banner-toggle"
              (click)="loadData(true)"
              [disabled]="loading()"
            >
              {{ loading() ? 'Scanning…' : '↻ Refresh' }}
            </button>

            <button
              type="button"
              class="stox-banner-toggle"
              (click)="collapsed.update(v => !v)"
            >
              {{ collapsed() ? '▼ Show' : '▲ Hide' }}
            </button>
          </div>
        </div>

        @if (!collapsed()) {
          <div class="stox-banner-body">
            @if (error(); as err) {
              <div class="stox-banner-tip">⚠️ {{ err }}</div>
            }

            <app-stox-grid
              [data]="data()?.picks ?? []"
              [columns]="columns"
              [defaultSort]="[{ id: 'btst_score', desc: true }]"
              [clickable]="true"
              [rowSymbolFn]="rowSymbol"
              [emptyText]="loading() ? 'Scanning for 2:00 PM next-day momentum candidates…' : 'No high-conviction BTST candidates matched right now.'"
              (rowClick)="onRowClick($event)"
            ></app-stox-grid>

            <div class="stox-banner-tip">
              ℹ️ Auto-refreshes at 2:00 PM IST (and every 5 min during 2:00–3:30 PM IST). Strictly read-only quantitative research — verify liquidity and respect stop-loss levels.
            </div>
          </div>
        }
      </div>
    </div>

    <!-- Templates MUST stay outside @if blocks for @ViewChild(..., { static: true }) -->
    <ng-template #symTpl let-row>
      <div class="stox-sym-cell">
        <stox-symbol-pill [symbol]="row.symbol" [tone]="row.verdict === 'BTST BUY' ? 'success' : 'info'" [showArrow]="true"></stox-symbol-pill>
        <div class="stox-sym-sub">{{ row.sector || 'Indian Equities' }}</div>
      </div>
    </ng-template>

    <ng-template #verdictTpl let-row>
      <stox-badge [tone]="row.verdict === 'BTST BUY' ? 'success' : 'info'">{{ row.verdict }}</stox-badge>
    </ng-template>

    <ng-template #scoreTpl let-row>
      <stox-metric-chip [tone]="row.btst_score >= 78 ? 'success' : 'info'">{{ row.btst_score }}</stox-metric-chip>
    </ng-template>

    <ng-template #entryTpl let-row>
      <stox-metric-chip tone="info">₹{{ row.entry_price | number:'1.1-2' }}</stox-metric-chip>
    </ng-template>

    <ng-template #targetTpl let-row>
      <stox-metric-chip tone="success">₹{{ row.target_price | number:'1.1-2' }} (+{{ row.expected_next_day_pct | number:'1.1-1' }}%)</stox-metric-chip>
    </ng-template>

    <ng-template #slTpl let-row>
      <stox-metric-chip tone="danger">₹{{ row.stop_loss | number:'1.1-2' }} (-{{ row.risk_pct | number:'1.1-1' }}%)</stox-metric-chip>
    </ng-template>

    <ng-template #rrTpl let-row>
      <span class="rr-pill">{{ row.rr_ratio | number:'1.2-2' }}x</span>
    </ng-template>

    <ng-template #dayChgTpl let-row>
      <span class="accent-green">+{{ row.day_change_pct | number:'1.2-2' }}%</span>
    </ng-template>

    <ng-template #reasonsTpl let-row>
      <div class="micro-tags">
        @for (r of row.reasons; track r) {
          <span class="micro-tag micro-tag--good">{{ r }}</span>
        }
      </div>
    </ng-template>
  `,
})
export class Btst2pmTableComponent implements OnInit, OnDestroy {
  @ViewChild('symTpl', { static: true }) symTpl!: TemplateRef<any>;
  @ViewChild('verdictTpl', { static: true }) verdictTpl!: TemplateRef<any>;
  @ViewChild('scoreTpl', { static: true }) scoreTpl!: TemplateRef<any>;
  @ViewChild('entryTpl', { static: true }) entryTpl!: TemplateRef<any>;
  @ViewChild('targetTpl', { static: true }) targetTpl!: TemplateRef<any>;
  @ViewChild('slTpl', { static: true }) slTpl!: TemplateRef<any>;
  @ViewChild('rrTpl', { static: true }) rrTpl!: TemplateRef<any>;
  @ViewChild('dayChgTpl', { static: true }) dayChgTpl!: TemplateRef<any>;
  @ViewChild('reasonsTpl', { static: true }) reasonsTpl!: TemplateRef<any>;

  universe = signal<string>('midcap250');
  loading = signal<boolean>(false);
  collapsed = signal<boolean>(false);
  error = signal<string | null>(null);
  data = signal<BtstResponse | null>(null);

  columns: StoxGridColumn<BtstPick>[] = [];
  private timerId: ReturnType<typeof setInterval> | null = null;

  rowSymbol = (row: BtstPick) => row.symbol;

  ngOnInit(): void {
    this.columns = [
      { id: 'symbol', header: 'Symbol', accessorFn: r => r.symbol, cellTemplate: this.symTpl, sortable: true },
      { id: 'verdict', header: 'Signal', accessorFn: r => r.verdict, cellTemplate: this.verdictTpl, sortable: true },
      { id: 'btst_score', header: 'Score', accessorFn: r => r.btst_score, cellTemplate: this.scoreTpl, sortable: true, align: 'right' },
      { id: 'entry_price', header: 'Entry', accessorFn: r => r.entry_price, cellTemplate: this.entryTpl, sortable: true, align: 'right' },
      { id: 'target_price', header: 'Next-Day Target', accessorFn: r => r.expected_next_day_pct, cellTemplate: this.targetTpl, sortable: true, align: 'right' },
      { id: 'stop_loss', header: 'Stop Loss', accessorFn: r => r.stop_loss, cellTemplate: this.slTpl, sortable: true, align: 'right' },
      { id: 'rr_ratio', header: 'R:R', accessorFn: r => r.rr_ratio, cellTemplate: this.rrTpl, sortable: true, align: 'right' },
      { id: 'day_change_pct', header: 'Day %', accessorFn: r => r.day_change_pct, cellTemplate: this.dayChgTpl, sortable: true, align: 'right' },
      { id: 'clv_pct', header: 'CLV %', accessorFn: r => `${r.clv_pct}%`, sortable: true, align: 'right', cellClass: 'col-mono' },
      { id: 'rvol', header: 'RVOL', accessorFn: r => `${r.rvol}x`, sortable: true, align: 'right', cellClass: 'col-mono' },
      { id: 'reasons', header: 'Why Next-Day Momentum', accessorFn: r => r.reasons.join(', '), cellTemplate: this.reasonsTpl, sortable: false, cellClass: 'col-pattern' },
    ];

    this.loadData(false);

    // Check every 60s; auto-refresh right at 2:00 PM IST and every 5m during 14:00-15:30 IST
    this.timerId = setInterval(() => {
      const now = new Date();
      const istOffsetMs = 5.5 * 60 * 60 * 1000;
      const ist = new Date(now.getTime() + now.getTimezoneOffset() * 60000 + istOffsetMs);
      const mins = ist.getHours() * 60 + ist.getMinutes();
      if (mins >= 14 * 60 && mins <= 15 * 60 + 30 && mins % 5 === 0) {
        this.loadData(true);
      }
    }, 60000);
  }

  ngOnDestroy(): void {
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
  }

  onUniverseChange(event: Event): void {
    const val = (event.target as HTMLSelectElement).value;
    this.universe.set(val);
    this.loadData(false);
  }

  async loadData(forceRefresh: boolean = false): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const res = await ApiService.getBtst2pm(this.universe(), forceRefresh, 12);
      this.data.set(res);
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to load 2:00 PM BTST scanner');
    } finally {
      this.loading.set(false);
    }
  }

  onRowClick(row: BtstPick): void {
    if (row?.symbol) {
      stocksStore.selectSymbol(row.symbol);
    }
  }
}
