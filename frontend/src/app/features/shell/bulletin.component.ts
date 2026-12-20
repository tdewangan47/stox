/**
 * Bulletin component: Full-width live market bulletin matching Jinja UI.
 * Displays macroeconomic sentiment pill, summary rationale, and link to latest news report.
 */

import { Component, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { AppStore } from '../../core/stores/app.store';

@Component({
  selector: 'app-bulletin',
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="bulletin-wrapper" *ngIf="bulletinData() as b">
      <div class="bulletin-strip" [ngClass]="'strip-' + sentimentClass(b.sentiment_label)">
        <div class="bulletin-top">
          <div class="bulletin-left">
            <span class="live-dot" [ngClass]="'dot-' + sentimentClass(b.sentiment_label)"></span>
            <span class="bulletin-badge">LIVE MARKET BULLETIN</span>
            <span class="sentiment-pill" [ngClass]="sentimentClass(b.sentiment_label)">
              {{ (b.sentiment_label || 'NEUTRAL') | uppercase }}
            </span>
          </div>

          <div class="bulletin-right">
            <span class="bulletin-meta">Macro telemetry &bull; Brent &bull; Global cues</span>
            <a href="/news_reports/latest_market_news.md" target="_blank" rel="noopener noreferrer" class="bulletin-action-link">
              📄 News Report ↗
            </a>
          </div>
        </div>

        <div class="bulletin-body">
          {{ b.summary || 'Synthesizing common global market tailwinds (S&P 500 futures, Crude Oil, DXY Dollar Index)...' }}
        </div>
      </div>
    </div>
  `,
  styles: [`
    .bulletin-wrapper {
      padding: 8px 12px 0 12px;
      width: 100%;
      box-sizing: border-box;
    }

    .bulletin-strip {
      background: linear-gradient(90deg, rgba(99, 102, 241, 0.14) 0%, rgba(15, 23, 42, 0.88) 45%, rgba(245, 158, 11, 0.08) 100%);
      border: 1px solid rgba(148, 163, 184, 0.18);
      border-left: 3px solid #f59e0b;
      border-radius: 10px;
      padding: 10px 16px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      box-shadow: 0 2px 10px rgba(0, 0, 0, 0.22);
    }

    .bulletin-strip.strip-bullish {
      border-left-color: #10b981;
      background: linear-gradient(90deg, rgba(16, 185, 129, 0.12) 0%, rgba(15, 23, 42, 0.88) 45%, rgba(99, 102, 241, 0.08) 100%);
    }

    .bulletin-strip.strip-bearish {
      border-left-color: #ef4444;
      background: linear-gradient(90deg, rgba(239, 68, 68, 0.13) 0%, rgba(15, 23, 42, 0.88) 45%, rgba(99, 102, 241, 0.08) 100%);
    }

    .bulletin-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }

    .bulletin-left {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    .live-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #f59e0b;
      box-shadow: 0 0 8px rgba(245, 158, 11, 0.8);
      animation: bulletinPulse 2s ease-in-out infinite;
    }
    .live-dot.dot-bullish {
      background: #10b981;
      box-shadow: 0 0 8px rgba(16, 185, 129, 0.8);
    }
    .live-dot.dot-bearish {
      background: #ef4444;
      box-shadow: 0 0 8px rgba(239, 68, 68, 0.8);
    }

    @keyframes bulletinPulse {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.45; transform: scale(0.85); }
    }

    .bulletin-badge {
      font-family: 'Outfit', sans-serif;
      font-size: 0.74rem;
      font-weight: 800;
      color: #f8fafc;
      letter-spacing: 0.08em;
    }

    .sentiment-pill {
      font-size: 0.67rem;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      letter-spacing: 0.06em;
    }
    .sentiment-pill.bullish {
      background: rgba(16, 185, 129, 0.18);
      color: #34d399;
      border: 1px solid rgba(16, 185, 129, 0.4);
    }
    .sentiment-pill.bearish {
      background: rgba(239, 68, 68, 0.18);
      color: #f87171;
      border: 1px solid rgba(239, 68, 68, 0.4);
    }
    .sentiment-pill.neutral {
      background: rgba(245, 158, 11, 0.16);
      color: #fbbf24;
      border: 1px solid rgba(245, 158, 11, 0.35);
    }

    .bulletin-right {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }

    .bulletin-meta {
      font-size: 0.7rem;
      color: #94a3b8;
    }

    .bulletin-action-link {
      color: #e2e8f0;
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid rgba(148, 163, 184, 0.25);
      border-radius: 999px;
      padding: 2px 10px;
      text-decoration: none;
      font-size: 0.71rem;
      font-weight: 600;
      display: inline-flex;
      align-items: center;
      gap: 4px;
      transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
    }
    .bulletin-action-link:hover {
      background: rgba(245, 158, 11, 0.15);
      border-color: rgba(245, 158, 11, 0.45);
      color: #fde68a;
    }

    .bulletin-body {
      font-size: 0.82rem;
      color: #cbd5e1;
      line-height: 1.45;
    }

    :host-context([data-theme='light']) .bulletin-strip {
      background: linear-gradient(90deg, rgba(245, 158, 11, 0.1) 0%, #ffffff 45%, rgba(99, 102, 241, 0.06) 100%);
      border-color: #cbd5e1;
      border-left-color: #d97706;
      box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
    }
    :host-context([data-theme='light']) .bulletin-strip.strip-bullish {
      background: linear-gradient(90deg, rgba(16, 185, 129, 0.1) 0%, #ffffff 45%, rgba(99, 102, 241, 0.05) 100%);
      border-left-color: #059669;
    }
    :host-context([data-theme='light']) .bulletin-strip.strip-bearish {
      background: linear-gradient(90deg, rgba(239, 68, 68, 0.09) 0%, #ffffff 45%, rgba(99, 102, 241, 0.05) 100%);
      border-left-color: #dc2626;
    }
    :host-context([data-theme='light']) .bulletin-badge { color: #0f172a; }
    :host-context([data-theme='light']) .bulletin-body { color: #334155; }
    :host-context([data-theme='light']) .bulletin-meta { color: #64748b; }
    :host-context([data-theme='light']) .sentiment-pill.bullish {
      background: #d1fae5;
      color: #065f46;
      border-color: rgba(5, 150, 105, 0.35);
    }
    :host-context([data-theme='light']) .sentiment-pill.bearish {
      background: #fee2e2;
      color: #991b1b;
      border-color: rgba(220, 38, 38, 0.35);
    }
    :host-context([data-theme='light']) .sentiment-pill.neutral {
      background: #fef3c7;
      color: #92400e;
      border-color: rgba(217, 119, 6, 0.35);
    }
    :host-context([data-theme='light']) .bulletin-action-link {
      background: #f8fafc;
      border-color: #cbd5e1;
      color: #334155;
    }
    :host-context([data-theme='light']) .bulletin-action-link:hover {
      background: #fef3c7;
      border-color: #f59e0b;
      color: #92400e;
    }

    @media (max-width: 768px) {
      .bulletin-wrapper { padding: 8px 10px 0 10px; }
      .bulletin-strip { padding: 9px 12px; }
      .bulletin-meta { display: none; }
      .bulletin-body { font-size: 0.78rem; }
    }
  `]
})
export class BulletinComponent {
  constructor(private appStore: AppStore) {}

  bulletinData = computed(() => {
    const status = this.appStore.status();
    const b = (status as any)?.bulletin;
    if (b && typeof b === 'object') {
      return b;
    }
    if (typeof b === 'string') {
      return { summary: b, sentiment_label: 'Neutral' };
    }
    return {
      summary: 'Macro bulletin unavailable or awaiting latest market telemetry.',
      sentiment_label: 'Neutral'
    };
  });

  sentimentClass(label: string): string {
    const l = (label || '').toLowerCase();
    if (l.includes('bull')) return 'bullish';
    if (l.includes('bear')) return 'bearish';
    return 'neutral';
  }
}
