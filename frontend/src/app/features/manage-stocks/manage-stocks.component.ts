/**
 * Manage Stocks Component:
 * Linear view of all 2,400+ NSE stocks in SQLite with active/disabled toggle
 * so disabled stocks are skipped during default analysis.
 */

import {
  Component,
  OnInit,
  TemplateRef,
  ViewChild,
  computed,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import {
  StoxGridComponent,
  StoxGridColumn,
} from '../../shared/data-grid/stox-grid.component';
import { STOX_UI_COMPONENTS } from '../../shared/ui';
import { stocksStore } from '../../core/stores/stocks.store';

export interface ManagedStockRow {
  symbol: string;
  name: string;
  sector: string;
  sub_sector?: string;
  exchange?: string;
  tags: string[];
  active: boolean;
  updated_at?: string;
  last_analyzed?: string;
  candle_latest_date?: string;
  candle_updated_at?: string;
  candle_status?: 'fresh' | 'stale' | 'missing';
  analysis_status?: 'fresh' | 'stale' | 'missing';
}

@Component({
  selector: 'app-manage-stocks',
  standalone: true,
  imports: [CommonModule, FormsModule, StoxGridComponent, ...STOX_UI_COMPONENTS],
  template: `
    <!-- Grid Cell Templates (kept outside @if/*ngIf for static ViewChild) -->
    <ng-template #symTpl let-row>
      <stox-symbol-pill [symbol]="row.symbol" [tone]="row.active ? 'success' : 'info'" [clickable]="false"></stox-symbol-pill>
    </ng-template>

    <ng-template #statusTpl let-row>
      <stox-badge [tone]="row.active ? 'success' : 'danger'">
        {{ row.active ? 'ACTIVE' : 'DISABLED' }}
      </stox-badge>
    </ng-template>

    <ng-template #tagsTpl let-row>
      <div class="micro-tags" *ngIf="row.tags?.length; else noTags">
        <span class="micro-tag" *ngFor="let t of row.tags.slice(0, 3)">{{ t }}</span>
        <span class="micro-tag" *ngIf="row.tags.length > 3">+{{ row.tags.length - 3 }}</span>
      </div>
      <ng-template #noTags><span class="col-muted">—</span></ng-template>
    </ng-template>

    <ng-template #candlesTpl let-row>
      <div class="ms-fresh-cell">
        <stox-badge [tone]="row.candle_status === 'fresh' ? 'success' : (row.candle_status === 'stale' ? 'warning' : 'danger')">
          {{ row.candle_status === 'fresh' ? 'FRESH' : (row.candle_status === 'stale' ? 'STALE' : 'MISSING') }}
        </stox-badge>
        <span class="col-mono ms-sub-date" *ngIf="row.candle_latest_date" [title]="row.candle_updated_at || row.candle_latest_date">
          {{ row.candle_latest_date }}<ng-container *ngIf="row.candle_updated_at"> · {{ formatLastAnalyzed(row.candle_updated_at) }}</ng-container>
        </span>
      </div>
    </ng-template>

    <ng-template #lastAnalyzedTpl let-row>
      <div class="ms-fresh-cell">
        <stox-badge [tone]="row.analysis_status === 'fresh' ? 'success' : (row.analysis_status === 'stale' ? 'warning' : 'danger')">
          {{ row.analysis_status === 'fresh' ? 'DONE' : (row.analysis_status === 'stale' ? 'STALE' : 'MISSING') }}
        </stox-badge>
        <span class="col-mono ms-sub-date" *ngIf="row.last_analyzed" [title]="row.last_analyzed">
          {{ formatLastAnalyzed(row.last_analyzed) }}
        </span>
      </div>
    </ng-template>

    <ng-template #actionTpl let-row>
      <button
        type="button"
        class="ms-toggle-btn"
        [class.ms-toggle-btn--disable]="row.active"
        [class.ms-toggle-btn--enable]="!row.active"
        [disabled]="busySymbol() === row.symbol || bulkBusy()"
        (click)="toggleOne(row, $event)"
      >
        {{ busySymbol() === row.symbol ? 'Saving...' : (row.active ? 'Disable' : 'Enable') }}
      </button>
    </ng-template>

    <div class="ms-container">
      <div class="stox-banner-wrap">
        <div class="stox-banner-card">
          <div class="stox-banner-header">
            <div class="stox-banner-title-block">
              <h2 class="stox-banner-heading">⚙️ Manage Stocks (DB Universe)</h2>
              <div class="stox-banner-sub">
                Linear list of all NSE stocks stored in SQLite. Disabled stocks are skipped during default analysis.
              </div>
            </div>
            <div class="stox-banner-controls">
              <span class="ms-kpi ms-kpi--total">Total: <strong>{{ totalCount() }}</strong></span>
              <span class="ms-kpi ms-kpi--active">Active: <strong>{{ activeCount() }}</strong></span>
              <span class="ms-kpi ms-kpi--disabled">Disabled: <strong>{{ disabledCount() }}</strong></span>
              <button type="button" class="stox-banner-toggle" (click)="loadStocks()" [disabled]="loading()">
                {{ loading() ? 'Refreshing...' : '↻ Refresh' }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Filter & Bulk Action Toolbar -->
      <div class="ms-toolbar">
        <input
          type="text"
          class="ms-search"
          placeholder="Search symbol, company name, or sector..."
          [ngModel]="searchQuery()"
          (ngModelChange)="searchQuery.set($event)"
        />

        <div class="ms-filter-pills">
          <button
            type="button"
            class="ms-pill"
            [class.active]="statusFilter() === 'all'"
            (click)="statusFilter.set('all')"
          >
            All ({{ totalCount() }})
          </button>
          <button
            type="button"
            class="ms-pill"
            [class.active]="statusFilter() === 'active'"
            (click)="statusFilter.set('active')"
          >
            Active ({{ activeCount() }})
          </button>
          <button
            type="button"
            class="ms-pill"
            [class.active]="statusFilter() === 'disabled'"
            (click)="statusFilter.set('disabled')"
          >
            Disabled ({{ disabledCount() }})
          </button>
          <button
            type="button"
            class="ms-pill"
            [class.active]="statusFilter() === 'stale_candles'"
            (click)="statusFilter.set('stale_candles')"
          >
            ⚠️ Stale Candles ({{ staleCandleCount() }})
          </button>
          <button
            type="button"
            class="ms-pill"
            [class.active]="statusFilter() === 'stale_analysis'"
            (click)="statusFilter.set('stale_analysis')"
          >
            ⏳ Stale Analysis ({{ staleAnalysisCount() }})
          </button>
        </div>

        <select
          class="ms-select"
          [ngModel]="sectorFilter()"
          (ngModelChange)="sectorFilter.set($event)"
        >
          <option value="">All Sectors</option>
          <option *ngFor="let sec of sectors()" [value]="sec">{{ sec }}</option>
        </select>

        <div class="ms-bulk-actions">
          <button
            type="button"
            class="ms-bulk-btn ms-bulk-btn--enable"
            [disabled]="bulkBusy() || filteredRows().length === 0"
            (click)="bulkSetFiltered(true)"
            title="Enable all currently filtered stocks"
          >
            Enable Filtered ({{ filteredRows().length }})
          </button>
          <button
            type="button"
            class="ms-bulk-btn ms-bulk-btn--disable"
            [disabled]="bulkBusy() || filteredRows().length === 0"
            (click)="bulkSetFiltered(false)"
            title="Disable all currently filtered stocks"
          >
            Disable Filtered ({{ filteredRows().length }})
          </button>
        </div>
      </div>

      <div class="ms-error" *ngIf="error()">⚠️ {{ error() }}</div>

      <app-stox-grid
        [data]="filteredRows()"
        [columns]="columns"
        [defaultSort]="[{ id: 'symbol', desc: false }]"
        [clickable]="false"
        [emptyText]="loading() ? 'Loading stocks from database...' : 'No stocks match your filter.'"
      ></app-stox-grid>
    </div>
  `,
  styles: [`
    .ms-container {
      display: flex;
      flex-direction: column;
      gap: 14px;
      padding: 16px 20px 32px;
    }

    .ms-fresh-cell {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      white-space: nowrap;
    }
    .ms-sub-date {
      font-size: 0.72rem;
      color: var(--tone-neutral-fg, #94a3b8);
    }

    .ms-kpi {
      font-size: 0.8rem;
      padding: 4px 10px;
      border-radius: 999px;
      background: rgba(148, 163, 184, 0.12);
      color: #cbd5e1;
      border: 1px solid rgba(148, 163, 184, 0.2);
    }

    .ms-kpi--active {
      background: rgba(16, 185, 129, 0.14);
      color: #6ee7b7;
      border-color: rgba(16, 185, 129, 0.3);
    }

    .ms-kpi--disabled {
      background: rgba(239, 68, 68, 0.14);
      color: #fca5a5;
      border-color: rgba(239, 68, 68, 0.3);
    }

    .ms-toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      padding: 12px 14px;
      border-radius: 12px;
      background: rgba(15, 23, 42, 0.72);
      border: 1px solid rgba(148, 163, 184, 0.18);
    }

    .ms-search {
      flex: 1 1 240px;
      min-width: 200px;
      padding: 8px 12px;
      border-radius: 8px;
      border: 1px solid rgba(148, 163, 184, 0.25);
      background: rgba(2, 6, 23, 0.6);
      color: #f1f5f9;
      font-size: 0.85rem;
    }

    .ms-select {
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid rgba(148, 163, 184, 0.25);
      background: rgba(2, 6, 23, 0.6);
      color: #f1f5f9;
      font-size: 0.82rem;
    }

    .ms-filter-pills {
      display: flex;
      gap: 6px;
    }

    .ms-pill {
      padding: 6px 12px;
      border-radius: 8px;
      border: 1px solid rgba(148, 163, 184, 0.25);
      background: rgba(30, 41, 59, 0.6);
      color: #cbd5e1;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
    }

    .ms-pill.active {
      background: rgba(56, 189, 248, 0.2);
      border-color: rgba(56, 189, 248, 0.55);
      color: #7dd3fc;
    }

    .ms-bulk-actions {
      display: flex;
      gap: 8px;
      margin-left: auto;
    }

    .ms-bulk-btn, .ms-toggle-btn {
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 0.78rem;
      font-weight: 600;
      cursor: pointer;
      border: 1px solid transparent;
    }

    .ms-bulk-btn--enable, .ms-toggle-btn--enable {
      background: rgba(16, 185, 129, 0.18);
      color: #34d399;
      border-color: rgba(16, 185, 129, 0.4);
    }

    .ms-bulk-btn--disable, .ms-toggle-btn--disable {
      background: rgba(239, 68, 68, 0.16);
      color: #f87171;
      border-color: rgba(239, 68, 68, 0.35);
    }

    .ms-bulk-btn:disabled, .ms-toggle-btn:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }

    .ms-error {
      padding: 10px 14px;
      border-radius: 8px;
      background: rgba(239, 68, 68, 0.14);
      border: 1px solid rgba(239, 68, 68, 0.35);
      color: #fca5a5;
      font-size: 0.85rem;
    }
  `],
})
export class ManageStocksComponent implements OnInit {
  @ViewChild('symTpl', { static: true }) symTpl!: TemplateRef<any>;
  @ViewChild('statusTpl', { static: true }) statusTpl!: TemplateRef<any>;
  @ViewChild('tagsTpl', { static: true }) tagsTpl!: TemplateRef<any>;
  @ViewChild('candlesTpl', { static: true }) candlesTpl!: TemplateRef<any>;
  @ViewChild('lastAnalyzedTpl', { static: true }) lastAnalyzedTpl!: TemplateRef<any>;
  @ViewChild('actionTpl', { static: true }) actionTpl!: TemplateRef<any>;

  formatLastAnalyzed(ts: string): string {
    if (!ts) return 'Never';
    try {
      const d = new Date(ts);
      if (Number.isNaN(d.getTime())) return ts.slice(0, 16).replace('T', ' ');
      return d.toLocaleString('en-IN', {
        day: '2-digit',
        month: 'short',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return ts.slice(0, 16).replace('T', ' ');
    }
  }

  rows = signal<ManagedStockRow[]>([]);
  loading = signal<boolean>(false);
  error = signal<string | null>(null);
  busySymbol = signal<string | null>(null);
  bulkBusy = signal<boolean>(false);

  searchQuery = signal<string>('');
  statusFilter = signal<'all' | 'active' | 'disabled' | 'stale_candles' | 'stale_analysis'>('all');
  sectorFilter = signal<string>('');

  columns: StoxGridColumn<ManagedStockRow>[] = [];

  readonly totalCount = computed(() => this.rows().length);
  readonly activeCount = computed(() => this.rows().filter(r => r.active).length);
  readonly disabledCount = computed(() => this.rows().filter(r => !r.active).length);
  readonly staleCandleCount = computed(() => this.rows().filter(r => r.candle_status !== 'fresh').length);
  readonly staleAnalysisCount = computed(() => this.rows().filter(r => r.analysis_status !== 'fresh').length);

  readonly sectors = computed(() => {
    const set = new Set<string>();
    for (const r of this.rows()) {
      if (r.sector) set.add(r.sector);
    }
    return Array.from(set).sort();
  });

  readonly filteredRows = computed(() => {
    const q = this.searchQuery().trim().toLowerCase();
    const st = this.statusFilter();
    const sec = this.sectorFilter();
    return this.rows().filter(r => {
      if (st === 'active' && !r.active) return false;
      if (st === 'disabled' && r.active) return false;
      if (st === 'stale_candles' && r.candle_status === 'fresh') return false;
      if (st === 'stale_analysis' && r.analysis_status === 'fresh') return false;
      if (sec && r.sector !== sec) return false;
      if (q) {
        const hay = `${r.symbol} ${r.name} ${r.sector}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  });

  ngOnInit(): void {
    this.columns = [
      {
        id: 'symbol',
        header: 'Symbol',
        accessorFn: r => r.symbol,
        cellTemplate: this.symTpl,
        sortable: true,
      },
      {
        id: 'name',
        header: 'Company Name',
        accessorFn: r => r.name,
        sortable: true,
      },
      {
        id: 'sector',
        header: 'Sector',
        accessorFn: r => r.sector,
        sortable: true,
      },
      {
        id: 'tags',
        header: 'Tags',
        accessorFn: r => (r.tags || []).join(', '),
        cellTemplate: this.tagsTpl,
        sortable: false,
      },
      {
        id: 'candles',
        header: 'Candles',
        accessorFn: r => r.candle_latest_date || '',
        cellTemplate: this.candlesTpl,
        sortable: true,
      },
      {
        id: 'last_analyzed',
        header: 'Analysis',
        accessorFn: r => r.last_analyzed || '',
        cellTemplate: this.lastAnalyzedTpl,
        sortable: true,
      },
      {
        id: 'active',
        header: 'Analysis Status',
        accessorFn: r => (r.active ? 'ACTIVE' : 'DISABLED'),
        cellTemplate: this.statusTpl,
        sortable: true,
        align: 'center',
      },
      {
        id: 'action',
        header: 'Action',
        accessorFn: r => (r.active ? 1 : 0),
        cellTemplate: this.actionTpl,
        sortable: false,
        align: 'right',
      },
    ];
    void this.loadStocks();
  }

  async loadStocks(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const res = await fetch('/api/manage-stocks');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      this.rows.set(Array.isArray(data?.stocks) ? data.stocks : []);
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to load stocks');
    } finally {
      this.loading.set(false);
    }
  }

  async toggleOne(row: ManagedStockRow, event: Event): Promise<void> {
    event.stopPropagation();
    const nextActive = !row.active;
    this.busySymbol.set(row.symbol);
    this.error.set(null);
    try {
      const res = await fetch('/api/manage-stocks/toggle', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Stox-Request': '1',
        },
        body: JSON.stringify({ symbol: row.symbol, active: nextActive }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      this.rows.update(list =>
        list.map(item => (item.symbol === row.symbol ? { ...item, active: nextActive } : item))
      );
      void stocksStore.refreshCurrentUniverse();
    } catch (e: any) {
      this.error.set(e?.message || `Failed to update ${row.symbol}`);
    } finally {
      this.busySymbol.set(null);
    }
  }

  async bulkSetFiltered(active: boolean): Promise<void> {
    const syms = this.filteredRows().map(r => r.symbol);
    if (syms.length === 0) return;
    this.bulkBusy.set(true);
    this.error.set(null);
    try {
      const res = await fetch('/api/manage-stocks/toggle', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Stox-Request': '1',
        },
        body: JSON.stringify({ symbols: syms, active }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const symSet = new Set(syms);
      this.rows.update(list =>
        list.map(item => (symSet.has(item.symbol) ? { ...item, active } : item))
      );
      void stocksStore.refreshCurrentUniverse();
    } catch (e: any) {
      this.error.set(e?.message || 'Bulk update failed');
    } finally {
      this.bulkBusy.set(false);
    }
  }
}
