/**
 * Global Stock Capsule Hover Tooltip:
 * Automatically shows a formatted tooltip with Stock Name, Sector, and Sub-Sector
 * whenever the user hovers over any stock capsule (.sym-pill, .sym-tag, .peer-chip, .apb-chip).
 */

import { Component, HostListener, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { stocksStore } from '../../core/stores/stocks.store';
import { Stock } from '../../core/models/stock.model';

interface TooltipState {
  symbol: string;
  name: string;
  sector: string;
  subSector: string;
  price: number | null;
  verdict: string | null;
  x: number;
  y: number;
  below: boolean;
}

const CAPSULE_SELECTOR = '.sym-pill, .sym-tag, .peer-chip, .apb-chip, [data-stock-symbol]';

@Component({
  selector: 'app-stock-capsule-tooltip',
  standalone: true,
  imports: [CommonModule],
  template: `
    @if (tip(); as t) {
      <div
        class="capsule-tooltip"
        [class.capsule-tooltip--below]="t.below"
        [style.left.px]="t.x"
        [style.top.px]="t.y"
        role="tooltip"
      >
        <div class="ct-top">
          <span class="ct-sym">{{ t.symbol }}</span>
          @if (t.verdict) {
            <span class="ct-verdict" [ngClass]="'ct-v-' + t.verdict.toLowerCase()">{{ t.verdict }}</span>
          }
        </div>
        <div class="ct-name">{{ t.name }}</div>
        <div class="ct-meta">
          <div class="ct-row">
            <span class="ct-lbl">Sector</span>
            <span class="ct-val">{{ t.sector }}</span>
          </div>
          @if (t.subSector) {
            <div class="ct-row">
              <span class="ct-lbl">Sub-Sector</span>
              <span class="ct-val ct-sub">{{ t.subSector }}</span>
            </div>
          }
        </div>
        @if (t.price !== null) {
          <div class="ct-footer">
            <span>LTP</span>
            <strong>₹{{ t.price | number:'1.2-2' }}</strong>
          </div>
        }
      </div>
    }
  `,
  styles: [`
    .capsule-tooltip {
      position: fixed;
      z-index: 9999;
      pointer-events: none;
      transform: translate(-50%, calc(-100% - 10px));
      min-width: 220px;
      max-width: 300px;
      background: rgba(15, 23, 42, 0.96);
      border: 1px solid rgba(56, 189, 248, 0.4);
      border-radius: 10px;
      padding: 10px 12px;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
      backdrop-filter: blur(12px);
      display: flex;
      flex-direction: column;
      gap: 6px;
      color: #f1f5f9;
      font-family: 'Inter', system-ui, sans-serif;
    }

    .capsule-tooltip--below {
      transform: translate(-50%, 10px);
    }

    .ct-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
    }

    .ct-sym {
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.82rem;
      font-weight: 700;
      color: #38bdf8;
    }

    .ct-verdict {
      font-size: 0.62rem;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 5px;
      text-transform: uppercase;
    }
    .ct-v-buy, .ct-v-accumulate { background: rgba(16, 185, 129, 0.22); color: #34d399; }
    .ct-v-hold { background: rgba(100, 116, 139, 0.25); color: #cbd5e1; }
    .ct-v-sell, .ct-v-reduce { background: rgba(239, 68, 68, 0.22); color: #f87171; }

    .ct-name {
      font-size: 0.8rem;
      font-weight: 600;
      color: #f8fafc;
      line-height: 1.3;
    }

    .ct-meta {
      display: flex;
      flex-direction: column;
      gap: 3px;
      padding-top: 4px;
      border-top: 1px solid rgba(255, 255, 255, 0.08);
    }

    .ct-row {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 10px;
      font-size: 0.72rem;
    }

    .ct-lbl {
      color: #64748b;
      font-weight: 600;
      flex-shrink: 0;
    }

    .ct-val {
      color: #cbd5e1;
      text-align: right;
      font-weight: 500;
    }

    .ct-sub {
      color: #c084fc;
    }

    .ct-footer {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-top: 4px;
      border-top: 1px solid rgba(255, 255, 255, 0.08);
      font-size: 0.72rem;
      color: #94a3b8;
    }

    .ct-footer strong {
      font-family: 'JetBrains Mono', monospace;
      color: #e2e8f0;
    }
  `]
})
export class StockCapsuleTooltipComponent {
  tip = signal<TooltipState | null>(null);
  private activeEl: HTMLElement | null = null;

  private stockMap = computed<Map<string, Stock>>(() => {
    const map = new Map<string, Stock>();
    for (const s of stocksStore.stocks()) {
      if (s?.symbol) {
        map.set(s.symbol.toUpperCase().trim(), s);
      }
    }
    return map;
  });

  @HostListener('document:mouseover', ['$event'])
  onMouseOver(event: MouseEvent): void {
    const target = event.target as HTMLElement | null;
    if (!target || typeof target.closest !== 'function') return;

    const capsule = target.closest(CAPSULE_SELECTOR) as HTMLElement | null;
    if (!capsule) {
      if (this.activeEl) {
        this.activeEl = null;
        this.tip.set(null);
      }
      return;
    }

    if (capsule === this.activeEl) return;

    const rawSym =
      capsule.getAttribute('data-stock-symbol') ||
      (capsule.textContent || '').trim().split(/\s+/)[0] ||
      '';
    const sym = rawSym.replace(/[^A-Za-z0-9&_-]/g, '').toUpperCase();
    if (!sym || sym.length > 20) return;

    const stock = this.stockMap().get(sym);
    if (!stock) return;

    const rect = capsule.getBoundingClientRect();
    const below = rect.top < 140;
    const x = Math.min(Math.max(rect.left + rect.width / 2, 130), window.innerWidth - 130);
    const y = below ? rect.bottom : rect.top;

    this.activeEl = capsule;
    this.tip.set({
      symbol: stock.symbol,
      name: stock.name || stock.symbol,
      sector: stock.sector || 'Indian Equities',
      subSector: stock.sub_sector || '',
      price: (stock.price_info as any)?.current_price ?? (stock.price_info as any)?.ltp ?? null,
      verdict: stock.synth_output?.structured_signal?.action_verdict || null,
      x,
      y,
      below,
    });
  }

  @HostListener('document:scroll')
  @HostListener('window:blur')
  clearTooltip(): void {
    if (this.activeEl) {
      this.activeEl = null;
      this.tip.set(null);
    }
  }
}
