/**
 * Portfolio Modal Component:
 * Displays user's Kite delivery holdings, portfolio summary, multi-agent long-term
 * and swing diagnostics, and forensic governance badges.
 */

import { Component, EventEmitter, OnInit, Output, TemplateRef, ViewChild, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { stocksStore } from '../../core/stores/stocks.store';

interface PortfolioHolding {
  symbol: string;
  company_name: string;
  sector: string;
  quantity: number;
  average_price: number;
  last_price: number;
  invested_value: number;
  current_value: number;
  pnl: number;
  pnl_pct: number;
  long_term_verdict: string;
  long_term_action: string;
  swing_action: string;
  governance_grade: string;
  peer_verdict?: string;
}

interface PortfolioSummary {
  total_holdings: number;
  total_invested: number;
  current_value: number;
  total_pnl: number;
  total_pnl_pct: number;
  profitable_count: number;
  losing_count: number;
}

@Component({
  selector: 'app-portfolio-modal',
  standalone: true,
  imports: [CommonModule, StoxGridComponent],
  template: `
    <div class="modal-overlay" (click)="close.emit()">
      <div class="modal-card" (click)="$event.stopPropagation()">
        
        <!-- Header -->
        <div class="modal-header">
          <div>
            <h2 class="modal-title">💼 Zerodha Kite Portfolio Diagnostics</h2>
            <p class="modal-sub">Multi-Agent Long-Term &amp; Swing Analysis with Governance Safeguards</p>
          </div>
          <button class="close-btn" (click)="close.emit()">✕</button>
        </div>

        <!-- Summary Metric Cards -->
        <div class="summary-grid" *ngIf="summary() as s">
          <div class="summary-card">
            <span class="card-label">Total Invested</span>
            <span class="card-val">Rs. {{ s.total_invested | number:'1.2-2' }}</span>
          </div>
          <div class="summary-card">
            <span class="card-label">Current Value</span>
            <span class="card-val">Rs. {{ s.current_value | number:'1.2-2' }}</span>
          </div>
          <div class="summary-card">
            <span class="card-label">Total P&amp;L</span>
            <span class="card-val" [style.color]="s.total_pnl >= 0 ? '#34d399' : '#f87171'">
              {{ s.total_pnl >= 0 ? '+' : '' }}Rs. {{ s.total_pnl | number:'1.2-2' }} ({{ s.total_pnl_pct }}%)
            </span>
          </div>
          <div class="summary-card">
            <span class="card-label">Holdings Count</span>
            <span class="card-val">{{ s.total_holdings }} ({{ s.profitable_count }}🟢 / {{ s.losing_count }}🔴)</span>
          </div>
        </div>

        <!-- Institutional Portfolio Risk Analytics Strip -->
        <div class="summary-grid" style="margin-top: 8px;" *ngIf="analytics() as a">
          <div class="summary-card" *ngIf="a.portfolio_beta !== undefined && a.portfolio_beta !== null">
            <span class="card-label">Portfolio Beta (vs Nifty)</span>
            <span class="card-val">{{ a.portfolio_beta | number:'1.2-2' }}x</span>
          </div>
          <div class="summary-card" *ngIf="a.var_cvar">
            <span class="card-label">1D VaR (95%) / CVaR</span>
            <span class="card-val" style="color: #fbbf24;">
              {{ a.var_cvar.var_95_pct | number:'1.2-2' }}% / {{ a.var_cvar.cvar_95_pct | number:'1.2-2' }}%
            </span>
          </div>
          <div class="summary-card" *ngIf="a.portfolio_heat">
            <span class="card-label">Open Stop-Loss Heat</span>
            <span class="card-val" [style.color]="(a.portfolio_heat.total_heat_pct || 0) > 8 ? '#f87171' : '#34d399'">
              {{ a.portfolio_heat.total_heat_pct | number:'1.2-2' }}%
            </span>
          </div>
          <div class="summary-card" *ngIf="a.hhi_concentration">
            <span class="card-label">Concentration (HHI)</span>
            <span class="card-val">{{ a.hhi_concentration.hhi | number:'1.0-0' }} ({{ a.hhi_concentration.grade }})</span>
          </div>
        </div>

        <div *ngIf="diversificationFlags().length > 0" style="display:flex; flex-wrap:wrap; gap:6px; margin: 8px 0 12px;">
          <span *ngFor="let flag of diversificationFlags()" class="micro-tag" style="background: rgba(248,113,113,0.14); color: #fca5a5; border: 1px solid rgba(248,113,113,0.3);">
            ⚠️ {{ flag }}
          </span>
        </div>

        <!-- Loading / Empty state -->
        <div class="loading-state" *ngIf="loading()">
          <span>⏳ Fetching portfolio telemetry and evaluating diagnostics...</span>
        </div>

        <!-- Holdings Table -->
        <div *ngIf="!loading() && holdings().length > 0">
          <div class="stox-filter-bar">
            <div class="stox-filter-pills" role="group" aria-label="P&amp;L filter">
              <button type="button" class="stox-filter-pill" [class.active]="pnlFilter() === 'ALL'" (click)="pnlFilter.set('ALL')">All ({{ holdings().length }})</button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="pnlFilter() === 'PROFIT'" (click)="pnlFilter.set('PROFIT')">Profit</button>
              <button type="button" class="stox-filter-pill pill-sell" [class.active]="pnlFilter() === 'LOSS'" (click)="pnlFilter.set('LOSS')">Loss</button>
            </div>
            <div class="stox-filter-pills" role="group" aria-label="Governance filter">
              <button type="button" class="stox-filter-pill" [class.active]="govFilter() === 'ALL'" (click)="govFilter.set('ALL')">All Gov</button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="govFilter() === 'SOUND'" (click)="govFilter.set('SOUND')">Sound</button>
              <button type="button" class="stox-filter-pill pill-sell" [class.active]="govFilter() === 'RISK'" (click)="govFilter.set('RISK')">Risk / Caution</button>
            </div>
            <select
              class="stox-filter-select"
              [value]="sectorFilter()"
              (change)="onSectorChange($event)"
              aria-label="Filter holdings by sector"
            >
              <option value="ALL">All Sectors</option>
              <option *ngFor="let sec of availableSectors()" [value]="sec">{{ sec }}</option>
            </select>
            <div class="stox-filter-search-wrap">
              <input
                type="text"
                class="stox-filter-search"
                [value]="searchQuery()"
                (input)="onSearchInput($event)"
                placeholder="Search symbol or company…"
                aria-label="Search holdings"
              />
              <button type="button" class="stox-filter-clear" *ngIf="searchQuery()" (click)="searchQuery.set('')" aria-label="Clear search">✕</button>
            </div>
            <button
              type="button"
              class="stox-filter-reset"
              *ngIf="pnlFilter() !== 'ALL' || govFilter() !== 'ALL' || sectorFilter() !== 'ALL' || searchQuery()"
              (click)="resetFilters()"
            >
              Reset
            </button>
          </div>

          <app-stox-grid
            [data]="filteredHoldings()"
            [columns]="gridColumns()"
            [clickable]="true"
            (rowClick)="onSelectHolding($event)"
            [emptyText]="'No portfolio holdings match your filters.'"
          ></app-stox-grid>
        </div>

        <div class="empty-state" *ngIf="!loading() && holdings().length === 0">
          <p>No active delivery holdings detected. Log in via Kite Connect or provide <code>storage/my_holdings.json</code> snapshot.</p>
        </div>

      </div>
    </div>

    <ng-template #pmSymTpl let-h>
      <b>{{ h.symbol }}</b>
      <div class="sub-text">{{ h.sector }}</div>
    </ng-template>
    <ng-template #pmAvgTpl let-h><span class="col-mono">Rs. {{ h.average_price | number:'1.2-2' }}</span></ng-template>
    <ng-template #pmLtpTpl let-h><span class="col-mono">Rs. {{ h.last_price | number:'1.2-2' }}</span></ng-template>
    <ng-template #pmValTpl let-h><span class="col-mono">Rs. {{ h.current_value | number:'1.2-2' }}</span></ng-template>
    <ng-template #pmPnlTpl let-h>
      <span class="col-mono bold" [class]="h.pnl >= 0 ? 'accent-green' : 'accent-red'">
        {{ h.pnl >= 0 ? '+' : '' }}Rs. {{ h.pnl | number:'1.2-2' }} ({{ h.pnl_pct }}%)
      </span>
    </ng-template>
    <ng-template #pmLtTpl let-h><div class="action-pill lt-pill">{{ h.long_term_action }}</div></ng-template>
    <ng-template #pmSwingTpl let-h><div class="action-pill swing-pill">{{ h.swing_action }}</div></ng-template>
    <ng-template #pmGovTpl let-h>
      <span class="badge" [ngClass]="'badge-' + (h.governance_grade || 'sound').toLowerCase()">
        {{ h.governance_grade || 'SOUND' }}
      </span>
    </ng-template>
  `,
  styles: [`
    .modal-overlay {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.85);
      backdrop-filter: blur(8px);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 2050;
      padding: 20px;
    }
    .modal-card {
      background: #0f172a;
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 16px;
      width: 96vw;
      max-width: 1680px;
      max-height: 90vh;
      overflow-y: auto;
      padding: 24px 28px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.85);
      display: flex;
      flex-direction: column;
      gap: 18px;
    }
    .modal-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      padding-bottom: 12px;
    }
    .modal-title { margin: 0; font-size: 1.25rem; color: #f8fafc; }
    .modal-sub { margin: 4px 0 0 0; font-size: 0.8rem; color: #94a3b8; }
    .close-btn {
      background: rgba(255, 255, 255, 0.08);
      border: none;
      color: #94a3b8;
      font-size: 1.1rem;
      width: 32px;
      height: 32px;
      border-radius: 8px;
      cursor: pointer;
    }
    .close-btn:hover { color: #f8fafc; background: rgba(255, 255, 255, 0.16); }

    .summary-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 12px;
    }
    .summary-card {
      background: rgba(30, 41, 59, 0.6);
      border: 1px solid rgba(255, 255, 255, 0.06);
      border-radius: 10px;
      padding: 12px 16px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .card-label { font-size: 0.75rem; color: #94a3b8; text-transform: uppercase; }
    .card-val { font-size: 1.05rem; font-weight: 700; color: #f8fafc; }

    .sub-text { font-size: 0.72rem; color: #64748b; margin-top: 2px; }

    .action-pill {
      font-size: 0.72rem;
      padding: 4px 8px;
      border-radius: 6px;
      line-height: 1.3;
    }
    .lt-pill { background: rgba(56, 189, 248, 0.12); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.25); }
    .swing-pill { background: rgba(52, 211, 153, 0.12); color: #34d399; border: 1px solid rgba(52, 211, 153, 0.25); }

    .badge {
      font-size: 0.7rem;
      padding: 3px 8px;
      border-radius: 6px;
      font-weight: 600;
    }
    .badge-sound { background: rgba(52, 211, 153, 0.2); color: #34d399; }
    .badge-elevated_risk { background: rgba(245, 158, 11, 0.2); color: #f59e0b; }
    .badge-high_risk { background: rgba(239, 68, 68, 0.2); color: #ef4444; }

    .loading-state, .empty-state {
      padding: 30px;
      text-align: center;
      color: #94a3b8;
      font-size: 0.85rem;
    }

    :host-context([data-theme='light']) .modal-overlay { background: rgba(15, 23, 42, 0.45); }
    :host-context([data-theme='light']) .modal-card {
      background: #ffffff;
      border-color: #cbd5e1;
      color: #0f172a;
    }
    :host-context([data-theme='light']) .modal-header { border-bottom-color: #e2e8f0; }
    :host-context([data-theme='light']) .modal-title,
    :host-context([data-theme='light']) .card-val { color: #0f172a; }
    :host-context([data-theme='light']) .modal-sub,
    :host-context([data-theme='light']) .card-label,
    :host-context([data-theme='light']) .sub-text,
    :host-context([data-theme='light']) .loading-state,
    :host-context([data-theme='light']) .empty-state { color: #475569; }
    :host-context([data-theme='light']) .close-btn { background: #f1f5f9; color: #334155; }
    :host-context([data-theme='light']) .summary-card {
      background: #f8fafc;
      border-color: #e2e8f0;
    }
  `]
})
export class PortfolioModalComponent implements OnInit {
  @Output() close = new EventEmitter<void>();

  holdings = signal<PortfolioHolding[]>([]);
  summary = signal<PortfolioSummary | null>(null);
  loading = signal<boolean>(true);
  searchQuery = signal<string>('');
  pnlFilter = signal<'ALL' | 'PROFIT' | 'LOSS'>('ALL');
  govFilter = signal<'ALL' | 'SOUND' | 'RISK'>('ALL');
  sectorFilter = signal<string>('ALL');

  availableSectors = computed<string[]>(() => {
    const set = new Set<string>();
    for (const h of this.holdings()) {
      const sec = (h.sector || '').trim();
      if (sec) set.add(sec);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  });

  filteredHoldings = computed<PortfolioHolding[]>(() => {
    const rows = this.holdings();
    const q = this.searchQuery().trim().toLowerCase();
    const pnl = this.pnlFilter();
    const gov = this.govFilter();
    const sec = this.sectorFilter();
    return rows.filter(h => {
      if (pnl === 'PROFIT' && (h.pnl ?? 0) < 0) return false;
      if (pnl === 'LOSS' && (h.pnl ?? 0) >= 0) return false;
      if (gov !== 'ALL') {
        const g = (h.governance_grade || '').toUpperCase();
        if (gov === 'SOUND' && g !== 'SOUND') return false;
        if (gov === 'RISK' && g === 'SOUND') return false;
      }
      if (sec !== 'ALL' && (h.sector || '').trim() !== sec) return false;
      if (q) {
        const hay = `${h.symbol} ${h.company_name || ''} ${h.sector || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  });

  onSearchInput(event: Event): void {
    this.searchQuery.set((event.target as HTMLInputElement).value);
  }

  onSectorChange(event: Event): void {
    this.sectorFilter.set((event.target as HTMLSelectElement).value);
  }

  resetFilters(): void {
    this.searchQuery.set('');
    this.pnlFilter.set('ALL');
    this.govFilter.set('ALL');
    this.sectorFilter.set('ALL');
  }

  @ViewChild('pmSymTpl', { static: true }) pmSymTpl!: TemplateRef<any>;
  @ViewChild('pmAvgTpl', { static: true }) pmAvgTpl!: TemplateRef<any>;
  @ViewChild('pmLtpTpl', { static: true }) pmLtpTpl!: TemplateRef<any>;
  @ViewChild('pmValTpl', { static: true }) pmValTpl!: TemplateRef<any>;
  @ViewChild('pmPnlTpl', { static: true }) pmPnlTpl!: TemplateRef<any>;
  @ViewChild('pmLtTpl', { static: true }) pmLtTpl!: TemplateRef<any>;
  @ViewChild('pmSwingTpl', { static: true }) pmSwingTpl!: TemplateRef<any>;
  @ViewChild('pmGovTpl', { static: true }) pmGovTpl!: TemplateRef<any>;

  gridColumns = computed<StoxGridColumn<PortfolioHolding>[]>(() => [
    { id: 'symbol', header: 'Symbol', accessorFn: r => r.symbol, cellTemplate: this.pmSymTpl },
    { id: 'quantity', header: 'Qty', accessorFn: r => r.quantity, cellClass: 'col-mono' },
    { id: 'average_price', header: 'Avg Price', accessorFn: r => r.average_price, cellTemplate: this.pmAvgTpl, cellClass: 'col-mono' },
    { id: 'last_price', header: 'LTP', accessorFn: r => r.last_price, cellTemplate: this.pmLtpTpl, cellClass: 'col-mono' },
    { id: 'current_value', header: 'Current Value', accessorFn: r => r.current_value, cellTemplate: this.pmValTpl, cellClass: 'col-mono' },
    { id: 'pnl', header: 'P&L', accessorFn: r => r.pnl, cellTemplate: this.pmPnlTpl, cellClass: 'col-mono' },
    { id: 'long_term_action', header: 'Long-Term Strategy', accessorFn: r => r.long_term_action, cellTemplate: this.pmLtTpl },
    { id: 'swing_action', header: 'Swing Action', accessorFn: r => r.swing_action, cellTemplate: this.pmSwingTpl },
    { id: 'governance_grade', header: 'Governance', accessorFn: r => r.governance_grade, cellTemplate: this.pmGovTpl },
  ]);

  constructor(private http: HttpClient) {}

  analytics = signal<any>(null);
  diversificationFlags = signal<string[]>([]);

  onSelectHolding(row: PortfolioHolding): void {
    if (row?.symbol) {
      stocksStore.selectSymbol(row.symbol);
      this.close.emit();
    }
  }

  ngOnInit(): void {
    this.http.get<any>('/api/portfolio').subscribe({
      next: (res) => {
        this.holdings.set(res.holdings || []);
        this.summary.set(res.summary || null);
        this.analytics.set(res.portfolio_analytics || null);
        this.diversificationFlags.set(res.diversification_flags || []);
        this.loading.set(false);
      },
      error: () => {
        this.loading.set(false);
      }
    });
  }
}
