/**
 * Dashboard component: Main content area with sidebar, macro catalysts, quick picks, fundamental picks, and stock grid.
 */

import { Component, AfterViewInit, ViewChild, ElementRef, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { StockGridComponent } from './stock-grid.component';
import { SidebarComponent } from './sidebar.component';
import { AddSymbolModalComponent } from './add-symbol-modal.component';
import { MacroCatalystsBannerComponent } from './macro-catalysts-banner.component';
import { Stock } from '../../core/models/stock.model';
import { stocksStore } from '../../core/stores/stocks.store';
import { TagTreeDropdownComponent } from '../../shared/tag-tree-dropdown/tag-tree-dropdown.component';

@Component({
  selector: 'app-dashboard',
  standalone: true,
  imports: [
    CommonModule,
    SidebarComponent,
    MacroCatalystsBannerComponent,
    StockGridComponent,
    AddSymbolModalComponent,
    TagTreeDropdownComponent
  ],
  template: `
    <div class="dashboard-container">
      <!-- Left Watchlist Sidebar -->
      <app-sidebar
        (stockSelect)="onSidebarSelect($event)"
        (addSymbol)="showAddSymbolModal.set(true)">
      </app-sidebar>

      <!-- Main Dashboard Stream -->
      <div class="dashboard-main-flow">
        <!-- Upcoming Macro Catalysts Banner -->
        <app-macro-catalysts-banner></app-macro-catalysts-banner>

        <!-- Watchlist Header Bar -->
        <div class="grid-header">
          <div class="grid-title-block">
            <span class="grid-icon">📊</span>
            <div>
              <div class="grid-title">
                Equities Decision Dashboard
                <span class="universe-tag">
                  {{ universeLabel() }}
                </span>
              </div>
              <div class="grid-sub">
                {{ stocksStore.filteredStocks().length }} of {{ stocksStore.stocks().length }} stocks shown &bull; Click any card or row for deep dive
              </div>
            </div>
          </div>
          <div class="grid-actions">
            <app-tag-tree-dropdown *ngIf="stocksStore.availableTags().length > 0"></app-tag-tree-dropdown>
            <button type="button" class="btn-grid-refresh" (click)="refreshData()">↻ Refresh</button>
            <button type="button" class="btn-grid-add" (click)="showAddSymbolModal.set(true)">➕ Add Symbol</button>
          </div>
        </div>

        <!-- Stock Cards Grid -->
        <app-stock-grid (selectStock)="onStockSelect($event)"></app-stock-grid>
      </div>
    </div>

    <!-- Add Symbol Modal (Partial Search & Watchlist Manager) -->
    <app-add-symbol-modal
      *ngIf="showAddSymbolModal()"
      (close)="showAddSymbolModal.set(false)">
    </app-add-symbol-modal>
  `,
  styles: [`
    :host {
      display: flex;
      flex: 1;
      width: 100%;
      max-width: 100%;
      min-width: 0;
      min-height: 0;
    }

    .dashboard-container {
      display: flex;
      flex: 1;
      width: 100%;
      max-width: 100%;
      min-width: 0;
      gap: 0;
      min-height: 0;
      align-items: flex-start;
    }

    .dashboard-main-flow {
      flex: 1;
      min-width: 0;
      max-width: 100%;
      overflow-x: hidden;
      display: flex;
      flex-direction: column;
      padding: 10px 12px 24px 12px;
      gap: 12px;
      box-sizing: border-box;
    }

    .dashboard-main-flow > * {
      min-width: 0;
      max-width: 100%;
    }

    .grid-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 12px 18px;
      background: linear-gradient(90deg, rgba(56, 189, 248, 0.13) 0%, rgba(15, 23, 42, 0.78) 65%);
      border: 1px solid rgba(56, 189, 248, 0.25);
      border-left: 3px solid #38bdf8;
      border-radius: 12px;
      backdrop-filter: blur(12px);
      flex-wrap: wrap;
      gap: 12px;
    }

    .grid-title-block {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .grid-icon {
      font-size: 1.35rem;
    }

    .grid-title {
      font-family: 'Outfit', sans-serif;
      font-size: 1rem;
      font-weight: 700;
      color: #f8fafc;
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    .grid-sub {
      font-size: 0.72rem;
      color: #94a3b8;
      margin-top: 2px;
    }

    .universe-tag {
      font-size: 0.69rem;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.15);
      color: #38bdf8;
      border: 1px solid rgba(56, 189, 248, 0.35);
    }

    .grid-actions {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }

    .btn-grid-refresh {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid rgba(255, 255, 255, 0.14);
      color: #38bdf8;
      padding: 5px 12px;
      border-radius: 7px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      transition: background 0.15s ease, border-color 0.15s ease;
    }

    .btn-grid-refresh:hover {
      background: rgba(56, 189, 248, 0.14);
      border-color: rgba(56, 189, 248, 0.4);
    }

    .btn-grid-add {
      background: linear-gradient(135deg, #0284c7, #6366f1);
      border: none;
      color: #fff;
      padding: 6px 13px;
      border-radius: 7px;
      font-size: 0.75rem;
      font-weight: 700;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      box-shadow: 0 2px 8px rgba(2, 132, 199, 0.28);
      transition: opacity 0.15s ease, transform 0.15s ease;
    }

    .btn-grid-add:hover {
      opacity: 0.92;
      transform: translateY(-1px);
    }

    :host-context([data-theme='light']) .grid-header {
      background: linear-gradient(90deg, rgba(2, 132, 199, 0.09) 0%, #f8fafc 65%);
      border-color: rgba(56, 189, 248, 0.4);
      border-left-color: #0284c7;
      box-shadow: 0 2px 10px rgba(15, 23, 42, 0.05);
    }

    :host-context([data-theme='light']) .grid-title {
      color: #0f172a;
    }

    :host-context([data-theme='light']) .grid-sub {
      color: #475569;
    }

    :host-context([data-theme='light']) .universe-tag {
      background: #e0f2fe;
      border-color: #7dd3fc;
      color: #0369a1;
    }

    :host-context([data-theme='light']) .btn-grid-refresh {
      background: #ffffff;
      border-color: #cbd5e1;
      color: #0284c7;
    }

    :host-context([data-theme='light']) .btn-grid-refresh:hover {
      background: #e0f2fe;
      border-color: #38bdf8;
    }

    .tag-filter-pills {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }

    .active-tag-pill {
      background: rgba(56, 189, 248, 0.22) !important;
      border-color: rgba(56, 189, 248, 0.55) !important;
      color: #7dd3fc !important;
    }

    @media (max-width: 900px) {
      .dashboard-container {
        flex-direction: column;
      }
      .dashboard-main-flow {
        padding: 12px 10px;
      }
    }
  `]
})
export class DashboardComponent {
  stocksStore = stocksStore;
  activeUniverse = stocksStore.activeUniverse;
  showAddSymbolModal = signal<boolean>(false);

  onStockSelect(stock: Stock): void {
    stocksStore.selectSymbol(stock.symbol);
  }

  universeLabel(): string {
    const activeTags = stocksStore.filter().tags;
    if (activeTags.length === 1) {
      return `Tag: ${activeTags[0]} (symbols.json)`;
    }
    if (activeTags.length > 1) {
      return `Tags (${activeTags.length}): ${activeTags.slice(0, 3).join(', ')}${activeTags.length > 3 ? '…' : ''}`;
    }
    return `Unified Universe (${stocksStore.stocks().length} stocks in symbols.json)`;
  }

  refreshData(): void {
    stocksStore.loadUniverse(this.activeUniverse());
  }

  onSidebarSelect(symbol: string): void {
    const card = document.querySelector(`[data-symbol="${symbol}"]`) as HTMLElement | null;
    if (card) {
      stocksStore.selectSymbol(null);
      card.scrollIntoView({ behavior: 'smooth', block: 'center' });
      card.style.outline = '2px solid #38bdf8';
      setTimeout(() => { card.style.outline = ''; }, 1600);
    } else {
      // Card is paginated/filtered out of the current DOM slice — open its detail view directly
      stocksStore.selectSymbol(symbol);
    }
  }
}
