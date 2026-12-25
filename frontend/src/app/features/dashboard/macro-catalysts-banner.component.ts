/**
 * Macro Catalysts Banner component:
 * Interactive visual SVG Timeline Graph for Upcoming High-Impact Market Catalysts,
 * Economic Releases, Weekly F&O Expiries, and Monthly F&O Expiries.
 */

import { Component, OnInit, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { stocksStore } from '../../core/stores/stocks.store';
import { compareDateStrings, formatDate } from '../../core/utils/date';

interface MacroCatalyst {
  date: string;
  impact: 'High' | 'Critical' | 'Elevated' | 'Medium' | 'Normal';
  event_name: string;
  affected_sectors: string[];
  note?: string;
}

interface TimelineNode {
  catalyst: MacroCatalyst;
  x: number;
  isTop: boolean;
  color: string;
  radius: number;
  shortLabel: string;
  shortDate: string;
  daysAway: string;
}

@Component({
  selector: 'app-macro-catalysts-banner',
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="events-banner-wrapper" *ngIf="catalysts().length">
      <div class="events-banner-card">
        <div class="events-banner-header">
          <div class="events-banner-title">
            <span>📅</span> UPCOMING HIGH-IMPACT MARKET CATALYSTS &amp; ECONOMIC CALENDAR
          </div>
          <div class="timeline-legend">
            <span class="leg-item"><span class="leg-dot dot-critical"></span>Critical</span>
            <span class="leg-item"><span class="leg-dot dot-high"></span>High</span>
            <span class="leg-item"><span class="leg-dot dot-elevated"></span>Monthly F&amp;O</span>
            <span class="leg-item"><span class="leg-dot dot-medium"></span>Weekly F&amp;O</span>
          </div>
        </div>

        <!-- Visual Horizontal SVG Timeline Graph -->
        <div class="timeline-scroll-wrap">
          <svg
            class="timeline-svg"
            [attr.viewBox]="'0 0 ' + svgWidth() + ' 132'"
            [style.min-width.px]="svgWidth()"
            preserveAspectRatio="xMinYMid meet"
          >
            <defs>
              <linearGradient id="tlTrackGrad" x1="0%" y1="0%" x2="100%" y2="0%">
                <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.85" />
                <stop offset="50%" stop-color="#a855f7" stop-opacity="0.65" />
                <stop offset="100%" stop-color="#f87171" stop-opacity="0.75" />
              </linearGradient>
            </defs>

            <!-- Main Timeline Axis -->
            <line
              x1="36"
              y1="66"
              [attr.x2]="svgWidth() - 36"
              y2="66"
              stroke="url(#tlTrackGrad)"
              stroke-width="3"
              stroke-linecap="round"
            />

            <!-- TODAY Marker -->
            <g>
              <circle cx="36" cy="66" r="5" fill="#38bdf8" />
              <text x="36" y="84" text-anchor="middle" class="tl-today-lbl">TODAY</text>
            </g>

            <!-- Event Nodes -->
            @for (n of timelineNodes(); track n.catalyst.event_name + n.catalyst.date) {
              <g
                class="tl-node"
                (mouseenter)="activeNode.set(n.catalyst)"
                (click)="activeNode.set(n.catalyst)"
              >
                <!-- Stem -->
                <line
                  [attr.x1]="n.x"
                  y1="66"
                  [attr.x2]="n.x"
                  [attr.y2]="n.isTop ? 34 : 98"
                  [attr.stroke]="n.color"
                  stroke-width="1.6"
                  stroke-opacity="0.7"
                />

                <!-- Outer glow ring for active or critical -->
                @if (isSelected(n.catalyst) || n.catalyst.impact === 'Critical') {
                  <circle
                    [attr.cx]="n.x"
                    cy="66"
                    [attr.r]="n.radius + 5"
                    [attr.fill]="n.color"
                    fill-opacity="0.2"
                  />
                }

                <!-- Main Node Circle -->
                <circle
                  [attr.cx]="n.x"
                  cy="66"
                  [attr.r]="n.radius"
                  [attr.fill]="n.color"
                  stroke="#0f172a"
                  stroke-width="2"
                />

                <!-- Label + Date (alternating top / bottom) -->
                <text
                  [attr.x]="n.x"
                  [attr.y]="n.isTop ? 16 : 112"
                  text-anchor="middle"
                  class="tl-event-lbl"
                  [attr.fill]="isSelected(n.catalyst) ? '#ffffff' : '#e2e8f0'"
                >
                  {{ n.shortLabel }}
                </text>
                <text
                  [attr.x]="n.x"
                  [attr.y]="n.isTop ? 29 : 125"
                  text-anchor="middle"
                  class="tl-date-lbl"
                  [attr.fill]="n.color"
                >
                  {{ n.shortDate }} · {{ n.daysAway }}
                </text>
              </g>
            }
          </svg>
        </div>

        <!-- Compact Selected/Hovered Event Detail Strip -->
        @if (selectedCatalyst(); as sel) {
          <div class="tl-detail-bar">
            <span class="event-date-chip">{{ formatDate(sel.date) }}</span>
            <span class="event-impact-chip" [ngClass]="'impact-' + sel.impact.toLowerCase()">
              {{ sel.impact }}
            </span>
            <strong class="tl-detail-name">{{ sel.event_name }}</strong>
            <span class="tl-detail-sectors">{{ sel.affected_sectors.join(' • ') }}</span>
          </div>
        }
      </div>
    </div>
  `,
  styles: [`
    .events-banner-wrapper {
      padding: 12px 20px 0 20px;
    }

    .events-banner-card {
      background: rgba(18, 26, 43, 0.65);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 12px;
      padding: 12px 16px;
      backdrop-filter: blur(12px);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .events-banner-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }

    .events-banner-title {
      font-family: 'Outfit', sans-serif;
      font-size: 0.82rem;
      font-weight: 700;
      color: #38bdf8;
      letter-spacing: 0.5px;
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .timeline-legend {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      font-size: 0.68rem;
      color: #94a3b8;
    }
    .leg-item {
      display: inline-flex;
      align-items: center;
      gap: 5px;
    }
    .leg-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      display: inline-block;
    }
    .dot-critical { background: #f87171; }
    .dot-high { background: #fbbf24; }
    .dot-elevated { background: #c084fc; }
    .dot-medium { background: #38bdf8; }

    .timeline-scroll-wrap {
      overflow-x: auto;
      scrollbar-width: thin;
      padding: 2px 0;
    }

    .timeline-svg {
      width: 100%;
      height: 132px;
      display: block;
    }

    .tl-node {
      cursor: pointer;
    }
    .tl-today-lbl {
      fill: #38bdf8;
      font-size: 9px;
      font-weight: 700;
      font-family: 'JetBrains Mono', monospace;
      letter-spacing: 0.5px;
    }
    .tl-event-lbl {
      font-size: 10.5px;
      font-weight: 700;
      font-family: 'Outfit', sans-serif;
    }
    .tl-date-lbl {
      font-size: 9px;
      font-weight: 600;
      font-family: 'JetBrains Mono', monospace;
    }

    .tl-detail-bar {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      padding: 6px 10px;
      border-radius: 8px;
      background: rgba(15, 23, 42, 0.65);
      border: 1px solid rgba(255, 255, 255, 0.06);
      font-size: 0.75rem;
    }
    .tl-detail-name {
      color: #f1f5f9;
      font-weight: 600;
    }
    .tl-detail-sectors {
      color: #94a3b8;
      font-size: 0.7rem;
      margin-left: auto;
    }

    .event-date-chip {
      font-size: 0.72rem;
      font-family: 'JetBrains Mono', monospace;
      color: #38bdf8;
      font-weight: 600;
    }

    .event-impact-chip {
      font-size: 0.64rem;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 6px;
      text-transform: uppercase;
    }
    .impact-critical {
      background: rgba(239, 68, 68, 0.2);
      color: #f87171;
      border: 1px solid rgba(239, 68, 68, 0.4);
    }
    .impact-high {
      background: rgba(245, 158, 11, 0.2);
      color: #fbbf24;
      border: 1px solid rgba(245, 158, 11, 0.4);
    }
    .impact-elevated {
      background: rgba(168, 85, 247, 0.2);
      color: #c084fc;
      border: 1px solid rgba(168, 85, 247, 0.4);
    }
    .impact-medium {
      background: rgba(56, 189, 248, 0.2);
      color: #38bdf8;
      border: 1px solid rgba(56, 189, 248, 0.4);
    }
    .impact-normal {
      background: rgba(100, 116, 139, 0.2);
      color: #94a3b8;
      border: 1px solid rgba(100, 116, 139, 0.4);
    }

    @media (max-width: 768px) {
      .events-banner-wrapper { padding: 8px 12px 0 12px; }
      .tl-detail-sectors { margin-left: 0; }
    }
  `]
})
export class MacroCatalystsBannerComponent implements OnInit {
  stocksStore = stocksStore;
  formatDate = formatDate;
  private liveEvents = signal<MacroCatalyst[]>([]);
  activeNode = signal<MacroCatalyst | null>(null);

  ngOnInit(): void {
    fetch('/api/events')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        const list = data?.upcoming_macro_catalysts;
        if (Array.isArray(list) && list.length > 0) {
          this.liveEvents.set(
            list
              .filter((item: any) => item && typeof item === 'object' && item.event_name)
              .map((item: any) => ({
                event_name: item.event_name,
                date: item.date || 'TBD',
                impact: (item.impact || 'High') as MacroCatalyst['impact'],
                affected_sectors: Array.isArray(item.affected_sectors)
                  ? item.affected_sectors
                  : ['Broad Market'],
                note: item.note,
              }))
          );
        }
      })
      .catch(() => {});
  }

  catalysts = computed<MacroCatalyst[]>(() => {
    const live = this.liveEvents();
    const map = new Map<string, MacroCatalyst>();

    for (const item of live) {
      const key = `${item.event_name}_${item.date}`;
      if (!map.has(key)) map.set(key, item);
    }

    if (map.size === 0) {
      const stocks = this.stocksStore.stocks();
      for (const s of stocks) {
        const macroList = s.events?.upcoming_macro_catalysts;
        if (Array.isArray(macroList)) {
          for (const item of macroList) {
            if (item && typeof item === 'object' && item.event_name) {
              const key = `${item.event_name}_${item.date}`;
              if (!map.has(key)) {
                map.set(key, {
                  event_name: item.event_name,
                  date: item.date || 'TBD',
                  impact: (item.impact || 'High') as MacroCatalyst['impact'],
                  affected_sectors: Array.isArray(item.affected_sectors)
                    ? item.affected_sectors
                    : ['Broad Market'],
                });
              }
            }
          }
        }
      }
    }

    return Array.from(map.values()).sort((a, b) => compareDateStrings(a.date, b.date));
  });

  svgWidth = computed<number>(() => {
    const count = this.catalysts().length;
    return Math.max(760, 120 + count * 125);
  });

  timelineNodes = computed<TimelineNode[]>(() => {
    const list = this.catalysts();
    const n = list.length;
    if (n === 0) return [];
    const width = this.svgWidth();
    const startX = 105;
    const endX = width - 70;
    const step = n > 1 ? (endX - startX) / (n - 1) : 0;
    const todayMs = new Date().setHours(0, 0, 0, 0);

    return list.map((c, idx) => {
      const x = Math.round(n > 1 ? startX + idx * step : width / 2);
      const isTop = idx % 2 === 0;
      const color = this.impactColor(c.impact);
      const radius = c.impact === 'Critical' ? 8 : c.impact === 'Elevated' ? 7 : 6;

      let daysAway = 'Soon';
      let shortDate = c.date;
      const parsed = Date.parse(c.date);
      if (!Number.isNaN(parsed)) {
        const dObj = new Date(parsed);
        shortDate = dObj.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' });
        const diff = Math.round((dObj.setHours(0, 0, 0, 0) - todayMs) / 86400000);
        daysAway = diff <= 0 ? 'Today' : `T-${diff}d`;
      }

      return {
        catalyst: c,
        x,
        isTop,
        color,
        radius,
        shortLabel: this.shortenName(c.event_name),
        shortDate,
        daysAway,
      };
    });
  });

  selectedCatalyst = computed<MacroCatalyst | null>(() => {
    return this.activeNode() || this.catalysts()[0] || null;
  });

  isSelected(c: MacroCatalyst): boolean {
    const sel = this.selectedCatalyst();
    return !!sel && sel.event_name === c.event_name && sel.date === c.date;
  }

  private impactColor(impact: MacroCatalyst['impact']): string {
    switch (impact) {
      case 'Critical':
        return '#f87171';
      case 'High':
        return '#fbbf24';
      case 'Elevated':
        return '#c084fc';
      case 'Medium':
        return '#38bdf8';
      default:
        return '#94a3b8';
    }
  }

  private shortenName(name: string): string {
    const low = (name || '').toLowerCase();
    if (low.includes('weekly f&o')) return 'Weekly F&O';
    if (low.includes('monthly f&o')) return 'Monthly F&O';
    if (low.includes('union budget')) return 'Union Budget';
    if (low.includes('rbi mpc')) return 'RBI MPC';
    if (low.includes('fomc')) return 'US Fed FOMC';
    if (low.includes('cpi')) return 'India CPI';
    if (low.includes('gdp')) return 'India GDP';
    return name.length > 18 ? name.slice(0, 17) + '…' : name;
  }
}
