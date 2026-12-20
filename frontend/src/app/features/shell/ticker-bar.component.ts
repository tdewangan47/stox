/**
 * Ticker Bar component: Horizontal ribbon at the very top of the page.
 * Displays real-time Indian market (GIFT Nifty, Nifty 50, Nifty Bank, Sensex, India VIX, Midcap 100, Nifty IT),
 * Global (S&P 500, Nasdaq, Dow, US VIX, Nikkei 225), FX/Yields/Commodities, and FII/DII flows.
 */

import { Component, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { AppStore } from '../../core/stores/app.store';
import { MacroTickerItem } from '../../core/models/status.model';

export type { MacroTickerItem };

type TickerGroup = 'india' | 'global' | 'macro' | 'flows';

interface TickerDisplayItem {
  indicator: string;
  label: string;
  formattedValue: string;
  pctChange: number | null;
  isPositiveVal: boolean;
  isLead: boolean;
  isStale: boolean;
  showDivider: boolean;
  tooltip: string;
}

const BANNER_ORDER: string[] = [
  'GIFT Nifty',
  'Nifty 50',
  'Nifty Bank',
  'Sensex',
  'India VIX',
  'Nifty Midcap 100',
  'Nifty Midcap 150',
  'Nifty IT',
  'S&P 500',
  'Nasdaq',
  'Dow Jones',
  'US VIX',
  'Nikkei 225',
  'USD / INR (Rupee)',
  'US Dollar Index (DXY)',
  'US 10Y Treasury Yield',
  'Brent Crude Oil',
  'Gold Futures',
  'Silver Futures',
  'WTI Crude Oil',
  'FII Net Flow (Rs Cr)',
  'DII Net Flow (Rs Cr)',
  'FII F&O Net Flow (Rs Cr)',
];

const SHORT_LABELS: Record<string, string> = {
  'GIFT Nifty': 'GIFT Nifty',
  'Nifty 50': 'Nifty 50',
  'Nifty Bank': 'Nifty Bank',
  'Sensex': 'Sensex',
  'India VIX': 'India VIX',
  'Nifty Midcap 100': 'Midcap 100',
  'Nifty Midcap 150': 'Midcap 150',
  'Nifty IT': 'Nifty IT',
  'S&P 500': 'S&P 500',
  'Nasdaq': 'Nasdaq',
  'Dow Jones': 'Dow',
  'US VIX': 'US VIX',
  'Nikkei 225': 'Nikkei 225',
  'USD / INR (Rupee)': 'USD/INR',
  'US Dollar Index (DXY)': 'DXY',
  'US 10Y Treasury Yield': 'US 10Y',
  'Brent Crude Oil': 'Brent',
  'Gold Futures': 'Gold',
  'Silver Futures': 'Silver',
  'WTI Crude Oil': 'WTI',
  'FII Net Flow (Rs Cr)': 'FII Net',
  'DII Net Flow (Rs Cr)': 'DII Net',
  'FII F&O Net Flow (Rs Cr)': 'FII F&O',
};

const GROUP_MAP: Record<string, TickerGroup> = {
  'GIFT Nifty': 'india',
  'Nifty 50': 'india',
  'Nifty Bank': 'india',
  'Sensex': 'india',
  'India VIX': 'india',
  'Nifty Midcap 100': 'india',
  'Nifty Midcap 150': 'india',
  'Nifty IT': 'india',
  'S&P 500': 'global',
  'Nasdaq': 'global',
  'Dow Jones': 'global',
  'US VIX': 'global',
  'Nikkei 225': 'global',
  'USD / INR (Rupee)': 'macro',
  'US Dollar Index (DXY)': 'macro',
  'US 10Y Treasury Yield': 'macro',
  'Brent Crude Oil': 'macro',
  'Gold Futures': 'macro',
  'Silver Futures': 'macro',
  'WTI Crude Oil': 'macro',
  'FII Net Flow (Rs Cr)': 'flows',
  'DII Net Flow (Rs Cr)': 'flows',
  'FII F&O Net Flow (Rs Cr)': 'flows',
};

@Component({
  selector: 'app-ticker-bar',
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="ticker-bar" (wheel)="onWheel($event)">
      <div class="ticker-track">
        @for (item of displayItems(); track item.indicator) {
          @if (item.showDivider) {
            <span class="ticker-divider" aria-hidden="true"></span>
          }
          <div
            class="ticker-item"
            [class.ticker-item--lead]="item.isLead"
            [class.ticker-item--stale]="item.isStale"
            [title]="item.tooltip"
          >
            @if (item.isLead) {
              <span class="lead-dot" aria-hidden="true"></span>
            }
            <span class="ticker-name">{{ item.label }}:</span>
            <span
              class="ticker-val"
              [class.ticker-up]="item.pctChange === null && item.isPositiveVal"
              [class.ticker-down]="item.pctChange === null && !item.isPositiveVal"
            >{{ item.formattedValue }}</span>
            @if (item.pctChange !== null) {
              <span [class.ticker-up]="item.pctChange >= 0" [class.ticker-down]="item.pctChange < 0">
                {{ item.pctChange >= 0 ? '+' : '' }}{{ item.pctChange | number:'1.2-2' }}%
              </span>
            }
          </div>
        }
        @empty {
          <div class="ticker-item loading">
            <span class="ticker-name">Loading Market &amp; Global Macro Tickers...</span>
          </div>
        }
      </div>
    </div>
  `,
  styles: [`
    .ticker-bar {
      background: rgba(10, 15, 26, 0.98);
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      padding: 5px 14px;
      display: flex;
      overflow-x: auto;
      white-space: nowrap;
      font-size: 0.72rem;
      scrollbar-width: none;
    }
    .ticker-bar::-webkit-scrollbar { display: none; }

    .ticker-track {
      display: inline-flex;
      align-items: center;
      gap: 16px;
    }

    .ticker-divider {
      display: inline-block;
      width: 1px;
      height: 13px;
      background: rgba(148, 163, 184, 0.25);
      flex-shrink: 0;
    }

    .ticker-item {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      flex-shrink: 0;
    }

    .ticker-item--lead {
      background: rgba(56, 189, 248, 0.12);
      border: 1px solid rgba(56, 189, 248, 0.28);
      border-radius: 999px;
      padding: 1px 8px;
    }

    .ticker-item--lead .ticker-name {
      color: #7dd3fc;
      font-weight: 700;
    }

    .lead-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: #38bdf8;
      box-shadow: 0 0 6px rgba(56, 189, 248, 0.85);
      flex-shrink: 0;
    }

    .ticker-item--stale {
      opacity: 0.78;
    }

    .ticker-name {
      color: #94a3b8;
      font-weight: 500;
    }

    .ticker-val {
      font-weight: 600;
      color: #f1f5f9;
      font-family: 'JetBrains Mono', monospace;
    }

    .ticker-up {
      color: #10b981;
      font-weight: 600;
      font-family: 'JetBrains Mono', monospace;
    }

    .ticker-down {
      color: #ef4444;
      font-weight: 600;
      font-family: 'JetBrains Mono', monospace;
    }

    :host-context([data-theme='light']) .ticker-up {
      color: #065f46;
      font-weight: 700;
    }

    :host-context([data-theme='light']) .ticker-down {
      color: #b91c1c;
      font-weight: 700;
    }

    .loading {
      color: #64748b;
      font-style: italic;
    }
  `]
})
export class TickerBarComponent {
  constructor(private appStore: AppStore) {}

  tickerItems = computed<MacroTickerItem[]>(() => {
    const status = this.appStore.status();
    if (status && Array.isArray(status.macro_items)) {
      return status.macro_items;
    }
    const raw = status?.bulletin?.raw_indicators?.indicators;
    if (Array.isArray(raw)) {
      return raw;
    }
    return [];
  });

  displayItems = computed<TickerDisplayItem[]>(() => {
    const rawItems = this.tickerItems();
    if (!rawItems.length) return [];

    const orderMap = new Map<string, number>(BANNER_ORDER.map((n, i) => [n, i]));
    const deduped = new Map<string, MacroTickerItem>();
    for (const it of rawItems) {
      if (it && it.indicator && !deduped.has(it.indicator)) {
        deduped.set(it.indicator, it);
      }
    }

    const sorted = Array.from(deduped.values()).sort((a, b) => {
      const ia = orderMap.get(a.indicator) ?? BANNER_ORDER.length;
      const ib = orderMap.get(b.indicator) ?? BANNER_ORDER.length;
      if (ia !== ib) return ia - ib;
      return a.indicator.localeCompare(b.indicator);
    });

    let prevGroup: TickerGroup | null = null;
    return sorted.map(item => {
      const group: TickerGroup = GROUP_MAP[item.indicator] ?? 'macro';
      const showDivider = prevGroup !== null && prevGroup !== group;
      prevGroup = group;

      const pct =
        typeof item.pct_change === 'number' && Number.isFinite(item.pct_change)
          ? item.pct_change
          : null;
      const numVal = Number(item.value);
      const isPositiveVal = Number.isFinite(numVal) ? numVal >= 0 : true;
      const staleNote = item.stale ? ' (cached)' : '';
      const summaryPart = item.summary ? ` — ${item.summary}` : '';

      return {
        indicator: item.indicator,
        label: SHORT_LABELS[item.indicator] ?? item.indicator,
        formattedValue: this.formatValue(item),
        pctChange: pct,
        isPositiveVal,
        isLead: item.indicator === 'GIFT Nifty',
        isStale: Boolean(item.stale),
        showDivider,
        tooltip: `${item.indicator}${summaryPart}${staleNote}`,
      };
    });
  });

  onWheel(event: WheelEvent): void {
    const el = event.currentTarget as HTMLElement | null;
    if (!el) return;
    if (Math.abs(event.deltaY) > Math.abs(event.deltaX) && el.scrollWidth > el.clientWidth) {
      el.scrollLeft += event.deltaY;
      event.preventDefault();
    }
  }

  private formatValue(item: MacroTickerItem): string {
    const num = Number(item.value);
    if (!Number.isFinite(num)) {
      return `${item.value ?? ''}${item.unit ? ' ' + item.unit : ''}`.trim();
    }
    const unit = (item.unit || '').trim();
    if (unit === 'USD') {
      return '$' + num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    if (unit === '%') {
      return num.toFixed(2) + '%';
    }
    if (unit === 'INR') {
      return '₹' + num.toFixed(2);
    }
    if (unit === 'Rs Cr') {
      const sign = num >= 0 ? '+' : '-';
      return `${sign}₹${Math.abs(Math.round(num)).toLocaleString('en-IN')} Cr`;
    }
    return num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
}
