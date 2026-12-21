/**
 * Sidebar: "Stocks Watchlist" navigation panel with compact stocks list.
 * Fixes layout & styling to match Jinja reference (Image 1).
 */

import { Component, signal, computed, Output, EventEmitter, ChangeDetectionStrategy, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { stocksStore } from '../../core/stores/stocks.store';
import { Stock } from '../../core/models/stock.model';
import { fmtPrice } from '../../core/utils/price';
import { APP_CONFIG } from '../../core/config/app.config';
import { TagTreeDropdownComponent } from '../../shared/tag-tree-dropdown/tag-tree-dropdown.component';

type SidebarViewMode = 'flat' | 'sector';
type SidebarFilter = 'ALL' | 'BUY' | 'ACCUMULATE' | 'HOLD' | 'SELL' | 'ACTIVE' | 'ML';

@Component({
  selector: 'app-sidebar',
  standalone: true,
  imports: [CommonModule, FormsModule, TagTreeDropdownComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="sidebar-shell" [style.width.px]="sidebarWidth()">
    <aside class="sidebar-watchlist-panel">
      <!-- Header -->
      <div class="sidebar-header">
        <div class="sidebar-title-row">
          <div class="sidebar-title">
            <span>📋</span> Stocks Universe
            <span class="sidebar-badge">{{ stocksStore.availableCount() }}/{{ stocksStore.stocks().length }}</span>
          </div>
        </div>

        <!-- Search Box -->
        <div class="sidebar-search-box">
          <input
            type="text"
            placeholder="🔍 Search symbol, sector..."
            [ngModel]="searchQuery()"
            (ngModelChange)="searchQuery.set($event)"
            class="sidebar-search-input">
          <button *ngIf="searchQuery()" class="sidebar-search-clear" (click)="searchQuery.set('')">✕</button>
        </div>

        <!-- Filter Count Chips -->
        <div class="sidebar-filters">
          <button class="stox-filter-pill" [class.active]="filterMode() === 'ALL'" (click)="setFilter('ALL')">
            All <span>{{ counts().all }}</span>
          </button>
          <button class="stox-filter-pill pill-buy" [class.active]="filterMode() === 'BUY'" (click)="setFilter('BUY')">
            BUY <span>{{ counts().buy }}</span>
          </button>
          <button class="stox-filter-pill pill-acc" [class.active]="filterMode() === 'ACCUMULATE'" (click)="setFilter('ACCUMULATE')">
            ACCUMULATE <span>{{ counts().accumulate }}</span>
          </button>
          <button class="stox-filter-pill pill-hold" [class.active]="filterMode() === 'HOLD'" (click)="setFilter('HOLD')">
            HOLD <span>{{ counts().hold }}</span>
          </button>
          <button class="stox-filter-pill pill-sell" [class.active]="filterMode() === 'SELL'" (click)="setFilter('SELL')">
            SELL <span>{{ counts().sell }}</span>
          </button>
          <button class="stox-filter-pill" [class.active]="filterMode() === 'ACTIVE'" (click)="setFilter('ACTIVE')">
            Active <span>{{ counts().active }}</span>
          </button>
          <button class="stox-filter-pill" [class.active]="filterMode() === 'ML'" (click)="setFilter('ML')" title="Show stocks with ML Win Probability">
            🤖 ML <span>{{ counts().ml }}</span>
          </button>
        </div>

        <!-- Tree Multiselect Tag Dropdown -->
        <div class="sidebar-tag-dropdown" *ngIf="stocksStore.availableTags().length > 0">
          <app-tag-tree-dropdown [compact]="true"></app-tag-tree-dropdown>
        </div>
      </div>

      <!-- View Toggle -->
      <div class="sidebar-view-toggle">
        <button class="sidebar-view-btn" [class.active]="viewMode() === 'flat'" (click)="viewMode.set('flat')">
          📋 Flat
        </button>
        <button class="sidebar-view-btn" [class.active]="viewMode() === 'sector'" (click)="viewMode.set('sector')">
          🏭 By Sector
        </button>
      </div>

      <!-- Add Symbol Button -->
      <button class="sidebar-add-btn" (click)="onAddSymbolClick()">
        🌐 ➕ Add Symbol
      </button>

      <!-- Scrollable Stocks List -->
      <div class="sidebar-list">
        <!-- Flat View -->
        <ng-container *ngIf="viewMode() === 'flat'">
          @for (stock of displayedStocks(); track stock.symbol) {
            <div class="sidebar-stock-item" [class.selected]="stock.symbol === selectedSymbol()" (click)="onSelect(stock.symbol)">
              <div class="stock-item-top">
                <div class="stock-names-wrap">
                  <span class="stock-sym">{{ stock.symbol }}</span>
                  <span class="stock-full-name" [title]="stock.name || stock.symbol">{{ stock.name || stock.symbol }}</span>
                </div>
                <span class="verdict-mini" [ngClass]="verdictClass(stock)">
                  {{ getVerdict(stock) }}
                </span>
              </div>
              <div class="stock-item-bottom">
                <span class="stock-price">{{ getPrice(stock) }}</span>
                <span class="stock-chg" *ngIf="stock.price_info.change_pct != null" [class.up]="(stock.price_info.change_pct || 0) >= 0" [class.down]="(stock.price_info.change_pct || 0) < 0">
                  {{ (stock.price_info.change_pct || 0) >= 0 ? '+' : '' }}{{ stock.price_info.change_pct | number:'1.2-2' }}%
                </span>
                <span class="stock-sec" [title]="stock.sector">{{ stock.sector }}</span>
              </div>
            </div>
          }
          @empty {
            <div class="sidebar-empty">No stocks match search</div>
          }
        </ng-container>

        <!-- Sector Grouped View -->
        <ng-container *ngIf="viewMode() === 'sector'">
          @for (grp of sectorGroups(); track grp.sector) {
            <div class="sector-group-header">
              <span>{{ grp.sector }}</span>
              <span class="sector-count-pill">{{ grp.stocks.length }}</span>
            </div>
            @for (stock of grp.stocks; track stock.symbol) {
              <div class="sidebar-stock-item" [class.selected]="stock.symbol === selectedSymbol()" (click)="onSelect(stock.symbol)">
                <div class="stock-item-top">
                  <div class="stock-names-wrap">
                    <span class="stock-sym">{{ stock.symbol }}</span>
                    <span class="stock-full-name" [title]="stock.name || stock.symbol">{{ stock.name || stock.symbol }}</span>
                  </div>
                  <span class="verdict-mini" [ngClass]="verdictClass(stock)">
                    {{ getVerdict(stock) }}
                  </span>
                </div>
                <div class="stock-item-bottom">
                  <span class="stock-price">{{ getPrice(stock) }}</span>
                  <span class="stock-chg" *ngIf="stock.price_info.change_pct != null" [class.up]="(stock.price_info.change_pct || 0) >= 0" [class.down]="(stock.price_info.change_pct || 0) < 0">
                    {{ (stock.price_info.change_pct || 0) >= 0 ? '+' : '' }}{{ stock.price_info.change_pct | number:'1.2-2' }}%
                  </span>
                  <span class="stock-sec" [title]="stock.name">{{ stock.name }}</span>
                </div>
              </div>
            }
          }
          @empty {
            <div class="sidebar-empty">No stocks match search</div>
          }
        </ng-container>
      </div>
    </aside>
    <div
      class="sidebar-resizer"
      [class.resizing]="isResizing()"
      (mousedown)="startResize($event)"
      (dblclick)="resetWidth()"
      title="Drag to resize stock universe width (double-click to reset)"
    ></div>
    </div>
  `,
  styles: [`
    :host {
      display: flex;
      position: sticky;
      top: 68px;
      height: calc(100vh - 68px);
      align-self: flex-start;
      flex-shrink: 0;
      z-index: 40;
    }

    .sidebar-shell {
      position: relative;
      display: flex;
      flex-shrink: 0;
      height: 100%;
      min-height: 0;
    }

    .sidebar-watchlist-panel {
      width: 100%;
      flex: 1;
      background: rgba(10, 15, 26, 0.85);
      border-right: 1px solid rgba(255, 255, 255, 0.08);
      display: flex;
      flex-direction: column;
      height: 100%;
      min-height: 0;
      overflow: hidden;
    }

    .sidebar-resizer {
      width: 6px;
      cursor: col-resize;
      background: transparent;
      transition: background 0.15s;
      flex-shrink: 0;
      margin-left: -3px;
      z-index: 10;
    }
    .sidebar-resizer:hover,
    .sidebar-resizer.resizing {
      background: rgba(56, 189, 248, 0.55);
    }

    .sidebar-header {
      padding: 14px 14px 10px 14px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.06);
      display: flex;
      flex-direction: column;
      gap: 10px;
    }

    .sidebar-title-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .sidebar-title {
      font-family: 'Outfit', sans-serif;
      font-size: 0.92rem;
      font-weight: 700;
      color: #fff;
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .sidebar-badge {
      background: rgba(56, 189, 248, 0.2);
      color: #38bdf8;
      border: 1px solid rgba(56, 189, 248, 0.35);
      font-size: 0.68rem;
      padding: 1px 7px;
      border-radius: 12px;
      font-weight: 700;
    }

    .sidebar-search-box {
      position: relative;
    }

    .sidebar-search-input {
      width: 100%;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.1);
      border-radius: 8px;
      padding: 6px 26px 6px 10px;
      color: #f1f5f9;
      font-size: 0.78rem;
      box-sizing: border-box;
      outline: none;
    }
    .sidebar-search-input:focus {
      border-color: #38bdf8;
    }

    .sidebar-search-clear {
      position: absolute;
      right: 8px;
      top: 50%;
      transform: translateY(-50%);
      background: none;
      border: none;
      color: #64748b;
      cursor: pointer;
      font-size: 0.75rem;
    }

    .sidebar-filters {
      display: flex;
      gap: 4px;
      overflow-x: auto;
      scrollbar-width: none;
    }
    .sidebar-filters::-webkit-scrollbar { display: none; }

    .sidebar-tags {
      flex-wrap: wrap;
      overflow-x: visible;
      gap: 5px;
      padding-top: 2px;
    }

    :host-context([data-theme='light']) .sidebar-filter-chip {
      background: #f1f5f9;
      border-color: #cbd5e1;
      color: #334155;
    }
    :host-context([data-theme='light']) .sidebar-filter-chip.active {
      background: #e0f2fe;
      border-color: #0284c7;
      color: #0369a1;
    }

    .sidebar-filter-chip {
      background: rgba(255, 255, 255, 0.04);
      border: 1px solid rgba(255, 255, 255, 0.08);
      color: #94a3b8;
      padding: 3px 8px;
      border-radius: 12px;
      font-size: 0.68rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }
    .sidebar-filter-chip.active {
      background: rgba(56, 189, 248, 0.18);
      border-color: #38bdf8;
      color: #38bdf8;
    }
    .sidebar-filter-chip span {
      font-size: 0.62rem;
      opacity: 0.8;
    }

    .sidebar-view-toggle {
      display: flex;
      padding: 6px 14px;
      gap: 6px;
    }

    .sidebar-view-btn {
      flex: 1;
      background: rgba(255, 255, 255, 0.04);
      border: 1px solid rgba(255, 255, 255, 0.08);
      color: #94a3b8;
      padding: 4px 8px;
      border-radius: 6px;
      font-size: 0.72rem;
      font-weight: 600;
      cursor: pointer;
    }
    .sidebar-view-btn.active {
      background: rgba(56, 189, 248, 0.15);
      border-color: #38bdf8;
      color: #38bdf8;
    }

    .sidebar-add-btn {
      margin: 0 14px 8px 14px;
      background: rgba(56, 189, 248, 0.12);
      border: 1px dashed rgba(56, 189, 248, 0.4);
      color: #38bdf8;
      padding: 6px;
      border-radius: 8px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.2s;
    }
    .sidebar-add-btn:hover {
      background: rgba(56, 189, 248, 0.22);
    }

    .sidebar-list {
      flex: 1;
      min-height: 0;
      overflow-y: auto;
      padding: 0 8px 14px 8px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }

    .sector-group-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 6px 8px 2px 8px;
      margin-top: 6px;
      font-size: 0.7rem;
      font-weight: 700;
      color: #94a3b8;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    }

    .sector-count-pill {
      background: rgba(255, 255, 255, 0.08);
      color: #38bdf8;
      font-size: 0.62rem;
      padding: 1px 6px;
      border-radius: 10px;
    }

    .sidebar-stock-item {
      padding: 8px 10px;
      border-radius: 8px;
      background: rgba(255, 255, 255, 0.02);
      border: 1px solid transparent;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 3px;
      transition: all 0.15s;
    }
    .sidebar-stock-item:hover {
      background: rgba(255, 255, 255, 0.06);
      border-color: rgba(56, 189, 248, 0.25);
    }
    .sidebar-stock-item.selected {
      background: rgba(56, 189, 248, 0.15);
      border-color: #38bdf8;
    }

    .stock-item-top {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 6px;
    }

    .stock-names-wrap {
      display: flex;
      flex-direction: column;
      overflow: hidden;
      min-width: 0;
      flex: 1;
    }

    .stock-sym {
      font-family: 'JetBrains Mono', monospace;
      font-weight: 700;
      font-size: 0.8rem;
      color: #fff;
    }

    .stock-full-name {
      font-size: 0.68rem;
      color: #94a3b8;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      line-height: 1.2;
      margin-top: 1px;
    }

    .verdict-mini {
      display: inline-flex;
      align-items: center;
      font-size: 0.62rem;
      font-weight: 600;
      padding: 2px 7px;
      border-radius: 999px;
      text-transform: uppercase;
      white-space: nowrap;
    }
    .verdict-mini.buy {
      background: var(--tone-success-bg, rgba(110, 196, 167, 0.09));
      color: var(--tone-success-fg, #6ec4a7);
      border: 1px solid var(--tone-success-border, rgba(110, 196, 167, 0.20));
    }
    .verdict-mini.accumulate {
      background: var(--tone-info-bg, rgba(124, 185, 220, 0.09));
      color: var(--tone-info-fg, #7cb9dc);
      border: 1px solid var(--tone-info-border, rgba(124, 185, 220, 0.20));
    }
    .verdict-mini.hold {
      background: var(--tone-neutral-bg, rgba(148, 163, 184, 0.08));
      color: var(--tone-neutral-fg, #aeb8c6);
      border: 1px solid var(--tone-neutral-border, rgba(148, 163, 184, 0.16));
    }
    .verdict-mini.reduce {
      background: var(--tone-warning-bg, rgba(217, 181, 116, 0.10));
      color: var(--tone-warning-fg, #d9b574);
      border: 1px solid var(--tone-warning-border, rgba(217, 181, 116, 0.22));
    }
    .verdict-mini.sell {
      background: var(--tone-danger-bg, rgba(217, 138, 140, 0.09));
      color: var(--tone-danger-fg, #d98a8c);
      border: 1px solid var(--tone-danger-border, rgba(217, 138, 140, 0.20));
    }
    .verdict-mini.active {
      background: var(--tone-neutral-bg, rgba(148, 163, 184, 0.08));
      color: var(--tone-neutral-fg, #aeb8c6);
      border: 1px solid var(--tone-neutral-border, rgba(148, 163, 184, 0.16));
    }

    .stock-item-bottom {
      display: flex;
      align-items: baseline;
      gap: 6px;
      font-size: 0.7rem;
    }

    .stock-price {
      font-family: 'JetBrains Mono', monospace;
      color: #cbd5e1;
      font-weight: 600;
    }

    .stock-chg {
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.65rem;
    }
    .stock-chg.up   { color: #10b981; }
    .stock-chg.down { color: #ef4444; }

    .stock-sec {
      color: #64748b;
      font-size: 0.62rem;
      margin-left: auto;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 90px;
    }

    .sidebar-empty {
      padding: 20px;
      text-align: center;
      color: #64748b;
      font-size: 0.75rem;
    }

    @media (max-width: 768px) {
      .sidebar-watchlist-panel {
        width: 100%;
        height: auto;
        max-height: 280px;
      }
    }
  `]
})
export class SidebarComponent implements OnDestroy {
  stocksStore = stocksStore;
  searchQuery = signal('');
  viewMode = signal<SidebarViewMode>('flat');
  filterMode = signal<SidebarFilter>('ALL');
  sidebarWidth = signal<number>(SidebarComponent.readStoredWidth());
  isResizing = signal<boolean>(false);

  private moveListener?: (e: MouseEvent) => void;
  private upListener?: () => void;

  private static readStoredWidth(): number {
    try {
      const raw = Number(localStorage.getItem('stox_sidebar_width'));
      if (Number.isFinite(raw) && raw >= APP_CONFIG.minSidebarWidth && raw <= APP_CONFIG.maxSidebarWidth) {
        return raw;
      }
    } catch {}
    return APP_CONFIG.defaultSidebarWidth;
  }

  startResize(event: MouseEvent): void {
    event.preventDefault();
    this.isResizing.set(true);
    const startX = event.clientX;
    const startW = this.sidebarWidth();

    this.moveListener = (e: MouseEvent) => {
      const next = Math.min(APP_CONFIG.maxSidebarWidth, Math.max(APP_CONFIG.minSidebarWidth, startW + (e.clientX - startX)));
      this.sidebarWidth.set(next);
    };
    this.upListener = () => {
      this.isResizing.set(false);
      try {
        localStorage.setItem('stox_sidebar_width', String(this.sidebarWidth()));
      } catch {}
      this.cleanupListeners();
    };
    document.addEventListener('mousemove', this.moveListener);
    document.addEventListener('mouseup', this.upListener);
  }

  resetWidth(): void {
    this.sidebarWidth.set(APP_CONFIG.defaultSidebarWidth);
    try {
      localStorage.setItem('stox_sidebar_width', String(APP_CONFIG.defaultSidebarWidth));
    } catch {}
  }

  private cleanupListeners(): void {
    if (this.moveListener) {
      document.removeEventListener('mousemove', this.moveListener);
      this.moveListener = undefined;
    }
    if (this.upListener) {
      document.removeEventListener('mouseup', this.upListener);
      this.upListener = undefined;
    }
  }

  ngOnDestroy(): void {
    this.cleanupListeners();
  }

  selectedSymbol = stocksStore.selectedSymbol;

  counts = computed(() => {
    const stocks = this.stocksStore.stocks();
    let buy = 0, accumulate = 0, hold = 0, sell = 0, active = 0, ml = 0;
    for (const s of stocks) {
      const v = (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().trim();
      if (v === 'BUY' || (v.includes('BUY') && !v.includes('ACCUMULATE'))) buy++;
      else if (v.includes('ACCUMULATE')) accumulate++;
      else if (v.includes('SELL')) sell++;
      else if (v.includes('HOLD')) hold++;
      if (s.queue_status === 'in_progress' || s.queue_status === 'pending') active++;
      const p = s.synth_output?.structured_signal?.ml_win_prob;
      if (typeof p === 'number' && Number.isFinite(p)) ml++;
    }
    return { all: stocks.length, buy, accumulate, hold, sell, active, ml };
  });

  displayedStocks = computed<Stock[]>(() => {
    const q = this.searchQuery().toLowerCase().trim();
    const mode = this.filterMode();
    const activeTags = this.stocksStore.filter().tags;
    let list = this.stocksStore.stocks();

    if (activeTags.length > 0) {
      const selected = new Set(activeTags);
      list = list.filter(s => (s.tags ?? []).some(t => selected.has(t)));
    }

    // Filter by mode (BUY and ACCUMULATE separated)
    if (mode === 'BUY') {
      list = list.filter(s => {
        const v = (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().trim();
        return v === 'BUY' || (v.includes('BUY') && !v.includes('ACCUMULATE'));
      });
    } else if (mode === 'ACCUMULATE') {
      list = list.filter(s => (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().includes('ACCUMULATE'));
    } else if (mode === 'HOLD') {
      list = list.filter(s => (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().includes('HOLD'));
    } else if (mode === 'SELL') {
      list = list.filter(s => (s.synth_output?.structured_signal?.action_verdict || '').toUpperCase().includes('SELL'));
    } else if (mode === 'ACTIVE') {
      list = list.filter(s => s.queue_status === 'in_progress' || s.queue_status === 'pending');
    } else if (mode === 'ML') {
      list = list.filter(s => {
        const p = s.synth_output?.structured_signal?.ml_win_prob;
        return typeof p === 'number' && Number.isFinite(p);
      });
    }

    // Filter by search query
    if (q) {
      list = list.filter(s => s.symbol.toLowerCase().includes(q) || s.name.toLowerCase().includes(q) || (s.sector || '').toLowerCase().includes(q));
    }

    // Sort alphabetically by company name (or symbol if name matches)
    return [...list].sort((a, b) => {
      const nameA = (a.name || a.symbol || '').toLowerCase();
      const nameB = (b.name || b.symbol || '').toLowerCase();
      return nameA.localeCompare(nameB);
    });
  });

  sectorGroups = computed<{ sector: string; stocks: Stock[] }[]>(() => {
    const list = this.displayedStocks();
    const map = new Map<string, Stock[]>();
    for (const s of list) {
      const sec = s.sector || 'General / Unclassified';
      if (!map.has(sec)) {
        map.set(sec, []);
      }
      map.get(sec)!.push(s);
    }
    const groups: { sector: string; stocks: Stock[] }[] = [];
    const sortedSectors = Array.from(map.keys()).sort();
    for (const sec of sortedSectors) {
      groups.push({ sector: sec, stocks: map.get(sec)! });
    }
    return groups;
  });

  setFilter(f: SidebarFilter): void {
    this.filterMode.set(f);
  }

  @Output() stockSelect = new EventEmitter<string>();
  @Output() addSymbol = new EventEmitter<void>();

  onSelect(symbol: string): void {
    this.stockSelect.emit(symbol);
  }

  onAddSymbolClick(): void {
    this.addSymbol.emit();
  }

  getVerdict(s: Stock): string {
    return s.synth_output?.structured_signal?.action_verdict || (s.queue_status === 'in_progress' ? 'RUNNING' : 'PENDING');
  }

  verdictClass(s: Stock): string {
    const v = this.getVerdict(s).toUpperCase().trim();
    if (v.includes('ACCUMULATE')) return 'accumulate';
    if (v.includes('BUY')) return 'buy';
    if (v.includes('HOLD')) return 'hold';
    if (v.includes('REDUCE')) return 'reduce';
    if (v.includes('SELL')) return 'sell';
    return 'active';
  }

  getPrice(s: Stock): string {
    return s.price_info?.price ? fmtPrice(s.price_info.price) : '--';
  }
}
