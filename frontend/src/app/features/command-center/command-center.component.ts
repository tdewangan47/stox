/**
 * Today's Command Center: Executive daily briefing & actionable trading desk.
 * Surfaces: Quick Actions, Data Health + Universe Posture, Market Pulse,
 * Top High-Conviction Setups, Verdict Upgrades, Fresh Catalysts, Top Movers & Sector Heatmap.
 */

import { Component, OnInit, signal, ChangeDetectionStrategy, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Router } from '@angular/router';
import { stocksStore } from '../../core/stores/stocks.store';

interface CommandCenterResponse {
  generated_at: string;
  market_bulletin?: string | null;
  verdict_breakdown?: {
    buy: number;
    accumulate: number;
    hold: number;
    sell: number;
    total: number;
  };
  top_conviction_picks?: Array<{
    symbol: string;
    verdict: string;
    confidence_pct: number | null;
    price: number | null;
    as_of_date: string;
    chart_pattern: string | null;
  }>;
  data_health: {
    total_active_stocks: number;
    analyzed_today_count: number;
    latest_analysis_at: string | null;
    quotes_total: number;
    quotes_fresh_today: number;
    latest_quote_at: string | null;
    catalyst_count: number;
    latest_catalyst_at: string | null;
  };
  market_pulse: {
    nifty_50?: any;
    sensex?: any;
    bank_nifty?: any;
    net_derived_nifty_pts?: number | null;
    advancing_sectors?: number;
    declining_sectors?: number;
    top_sectors?: any[];
    bottom_sectors?: any[];
    sector_indices?: Array<{
      id?: string;
      sector?: string;
      sector_name?: string;
      index_name: string;
      ticker: string;
      level: number | null;
      day_change_pts?: number | null;
      day_change_pct: number | null;
      nifty_weight_pct?: number | null;
      nifty_contribution_pts?: number | null;
      date?: string;
    }>;
  };
  fresh_catalysts: Array<{
    symbol: string;
    company_name: string;
    title: string;
    category: string;
    tier: string;
    total_score: number | null;
    announced_at: string | null;
  }>;
  verdict_changes: Array<{
    symbol: string;
    old_verdict: string;
    new_verdict: string;
    confidence_pct: number | null;
    prev_confidence_pct: number | null;
    price: number | null;
    as_of_date: string;
    chart_pattern: string | null;
  }>;
  top_gainers: Array<{
    symbol: string;
    name: string;
    ltp: number;
    prev_close: number;
    change_pct: number;
  }>;
  top_losers: Array<{
    symbol: string;
    name: string;
    ltp: number;
    prev_close: number;
    change_pct: number;
  }>;
}

@Component({
  selector: 'app-command-center',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="cc-wrap">
      <!-- Header & Quick Actions -->
      <div class="cc-header">
        <div>
          <h2 class="cc-title">🧭 Today's Command Center</h2>
          <div class="cc-sub">
            Actionable daily briefing — market posture, high-conviction setups, verdict shifts &amp; catalysts
          </div>
        </div>
        <div class="cc-actions">
          <button type="button" class="cc-quick-btn" (click)="go('/analyze')">🔬 Quick Analyze</button>
          <button type="button" class="cc-quick-btn" (click)="go('/table-quick-picks')">🎯 Quick Picks</button>
          <button type="button" class="cc-quick-btn" (click)="go('/catalysts')">⚡ Catalysts</button>
          <button type="button" class="cc-refresh-btn" [disabled]="loading()" (click)="load()">
            {{ loading() ? '⏳ Refreshing…' : '🔄 Refresh' }}
          </button>
        </div>
      </div>

      @if (error()) {
        <div class="cc-error">⚠️ {{ error() }}</div>
      } @else if (data(); as d) {
        <!-- Market Bulletin Strip (if available) -->
        @if (bulletinText(d); as bText) {
          <div class="cc-bulletin">
            <span class="bul-badge">📡 MACRO BRIEF</span>
            <span class="bul-text">{{ bText }}</span>
          </div>
        }

        <!-- 1. KPI & Universe Posture Strip -->
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">📊 Analysis Coverage</span>
              <span class="kpi-pct">{{ coveragePct(d) }}%</span>
            </div>
            <div class="kpi-val">{{ d.data_health.analyzed_today_count }} <span class="kpi-denom">/ {{ d.data_health.total_active_stocks }}</span></div>
            <div class="kpi-bar"><div class="kpi-bar-fill" [style.width.%]="coveragePct(d)"></div></div>
            <div class="kpi-sub">Latest: {{ shortTs(d.data_health.latest_analysis_at) }}</div>
          </div>

          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">🎯 Universe Posture</span>
              @if (d.verdict_breakdown; as vb) {
                <span class="kpi-pct">{{ vb.total }} rated</span>
              }
            </div>
            @if (d.verdict_breakdown; as vb) {
              <div class="posture-counts">
                <span class="p-chip p-buy">BUY {{ vb.buy }}</span>
                <span class="p-chip p-acc">ACC {{ vb.accumulate }}</span>
                <span class="p-chip p-hold">HOLD {{ vb.hold }}</span>
                <span class="p-chip p-sell">SELL {{ vb.sell }}</span>
              </div>
              <div class="posture-bar" *ngIf="vb.total > 0">
                <div class="pb-buy" [style.width.%]="(vb.buy / vb.total) * 100"></div>
                <div class="pb-acc" [style.width.%]="(vb.accumulate / vb.total) * 100"></div>
                <div class="pb-hold" [style.width.%]="(vb.hold / vb.total) * 100"></div>
                <div class="pb-sell" [style.width.%]="(vb.sell / vb.total) * 100"></div>
              </div>
            }
          </div>

          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">💹 Live Quotes Fresh</span>
            </div>
            <div class="kpi-val">{{ d.data_health.quotes_fresh_today }} <span class="kpi-denom">/ {{ d.data_health.quotes_total }}</span></div>
            <div class="kpi-sub">Updated: {{ shortTs(d.data_health.latest_quote_at) }}</div>
          </div>

          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">🔥 Corporate Catalysts</span>
            </div>
            <div class="kpi-val">{{ d.data_health.catalyst_count }} <span class="kpi-denom">tracked</span></div>
            <div class="kpi-sub">Last scan: {{ shortTs(d.data_health.latest_catalyst_at) }}</div>
          </div>
        </div>

        <!-- 2. Market Pulse & Sectoral Indices -->
        <div class="cc-section">
          <div class="sec-head-row">
            <div class="sec-title">📈 Market Pulse &amp; Sectoral Indices</div>
            <div class="sec-head-right">
              @if (d.market_pulse.sector_indices && d.market_pulse.sector_indices.length > 0) {
                <div class="sec-breadth">
                  <span class="sb-pill sb-up">▲ {{ d.market_pulse.advancing_sectors ?? 0 }} Up</span>
                  <span class="sb-pill sb-dn">▼ {{ d.market_pulse.declining_sectors ?? 0 }} Down</span>
                  @if (d.market_pulse.net_derived_nifty_pts !== null && d.market_pulse.net_derived_nifty_pts !== undefined) {
                    <span class="sb-pill sb-net" [class.pos]="d.market_pulse.net_derived_nifty_pts >= 0" [class.neg]="d.market_pulse.net_derived_nifty_pts < 0">
                      Nifty Impact: {{ d.market_pulse.net_derived_nifty_pts >= 0 ? '+' : '' }}{{ d.market_pulse.net_derived_nifty_pts }} pts
                    </span>
                  }
                </div>
              }
              <button type="button" class="link-btn" (click)="go('/sector-cycles')">Sector Cycles →</button>
            </div>
          </div>

          @if (d.market_pulse.nifty_50 || d.market_pulse.sensex || d.market_pulse.bank_nifty) {
            <div class="pulse-row">
              @for (idx of [d.market_pulse.nifty_50, d.market_pulse.sensex, d.market_pulse.bank_nifty]; track $index) {
                @if (idx) {
                  <div class="pulse-card" [class.pulse-up]="(idx.day_change_pct ?? 0) >= 0" [class.pulse-dn]="(idx.day_change_pct ?? 0) < 0">
                    <div class="p-name">{{ idx.index_name }} <span class="p-tkr">{{ idx.ticker }}</span></div>
                    <div class="p-lvl">{{ idx.level !== null ? (idx.level | number:'1.2-2') : '—' }}</div>
                    <div class="p-chg" [class.pos]="(idx.day_change_pct ?? 0) >= 0" [class.neg]="(idx.day_change_pct ?? 0) < 0">
                      {{ idx.day_change_pct !== null ? ((idx.day_change_pct >= 0 ? '+' : '') + idx.day_change_pct.toFixed(2) + '%') : '—' }}
                      @if (idx.day_change_pts !== null && idx.day_change_pts !== undefined) {
                        <span class="p-pts">({{ idx.day_change_pts >= 0 ? '+' : '' }}{{ idx.day_change_pts | number:'1.1-1' }})</span>
                      }
                      @if (idx.date) { <span class="p-dt">· {{ idx.date }}</span> }
                    </div>
                  </div>
                }
              }
            </div>
          }

          <!-- Prominent Sectoral Indices Heatmap -->
          @if (sortedSectorIndices(d).length > 0) {
            <div class="sector-sub-head">
              <span class="sector-sub-title">🏭 NSE Sectoral Indices ({{ sortedSectorIndices(d).length }})</span>
              <div class="sector-sort-group">
                <button type="button" class="sort-pill" [class.active]="sectorSort() === 'pct'" (click)="sectorSort.set('pct')">% Change</button>
                <button type="button" class="sort-pill" [class.active]="sectorSort() === 'pts'" (click)="sectorSort.set('pts')">Nifty Pts</button>
                <button type="button" class="sort-pill" [class.active]="sectorSort() === 'name'" (click)="sectorSort.set('name')">A–Z</button>
              </div>
            </div>
            <div class="sector-idx-grid">
              @for (s of sortedSectorIndices(d); track s.ticker || s.index_name) {
                <div
                  class="sec-idx-card clickable"
                  [class.sec-pos]="(s.day_change_pct ?? 0) > 0"
                  [class.sec-neg]="(s.day_change_pct ?? 0) < 0"
                  [class.sec-strong-pos]="(s.day_change_pct ?? 0) >= 1"
                  [class.sec-strong-neg]="(s.day_change_pct ?? 0) <= -1"
                  (click)="go('/sector-cycles')"
                  title="Open Sector Cycles & Quality"
                >
                  <div class="sec-idx-top">
                    <span class="sec-idx-name">{{ s.index_name || s.sector_name || s.sector }}</span>
                    <span class="sec-idx-chg" [class.pos]="(s.day_change_pct ?? 0) >= 0" [class.neg]="(s.day_change_pct ?? 0) < 0">
                      {{ s.day_change_pct !== null ? ((s.day_change_pct >= 0 ? '+' : '') + s.day_change_pct.toFixed(2) + '%') : '—' }}
                    </span>
                  </div>
                  <div class="sec-idx-bot">
                    <span class="sec-idx-lvl">{{ s.level !== null ? (s.level | number:'1.2-2') : '—' }}</span>
                    @if (s.nifty_contribution_pts !== null && s.nifty_contribution_pts !== undefined) {
                      <span class="sec-idx-contrib" [class.pos]="s.nifty_contribution_pts >= 0" [class.neg]="s.nifty_contribution_pts < 0">
                        {{ s.nifty_contribution_pts >= 0 ? '+' : '' }}{{ s.nifty_contribution_pts.toFixed(1) }} pts
                      </span>
                    }
                  </div>
                </div>
              }
            </div>
          } @else {
            <div class="empty-msg">
              Sectoral indices cache not populated yet.
              <button type="button" class="link-btn" (click)="go('/sector-cycles')">Open Sector Cycles to fetch →</button>
            </div>
          }
        </div>

        <!-- 3. Top High-Conviction Setups Today -->
        @if (d.top_conviction_picks && d.top_conviction_picks.length > 0) {
          <div class="cc-section">
            <div class="sec-head-row">
              <div class="sec-title">🎯 Top High-Conviction Setups</div>
              <button type="button" class="link-btn" (click)="go('/table-quick-picks')">View All Picks →</button>
            </div>
            <div class="picks-grid">
              @for (p of d.top_conviction_picks; track p.symbol) {
                <div class="pick-card" (click)="openStock(p.symbol)">
                  <div class="pick-top">
                    <span class="sym-pill">{{ p.symbol }}</span>
                    <span class="verdict-pill" [class.v-buy]="p.verdict.toUpperCase().includes('BUY')">{{ p.verdict }}</span>
                  </div>
                  <div class="pick-mid">
                    <span class="pick-px">{{ p.price !== null ? ('₹' + (p.price | number:'1.2-2')) : '—' }}</span>
                    @if (p.confidence_pct !== null) {
                      <span class="score-pill high-score">{{ p.confidence_pct }}% conf</span>
                    }
                  </div>
                  @if (p.chart_pattern) {
                    <div class="pick-pat">📐 {{ p.chart_pattern }}</div>
                  }
                </div>
              }
            </div>
          </div>
        }

        <!-- 4. Actionable Feeds (2-Column: Verdict Shifts & Fresh Catalysts) -->
        <div class="two-col">
          <div class="cc-section">
            <div class="sec-title">🔀 Recent Verdict Shifts ({{ d.verdict_changes.length }})</div>
            @if (d.verdict_changes.length === 0) {
              <div class="empty-msg">No verdict changes detected yet.</div>
            } @else {
              <div class="list-stack">
                @for (v of d.verdict_changes.slice(0, 8); track v.symbol + v.as_of_date) {
                  <div class="list-row clickable" (click)="openStock(v.symbol)">
                    <span class="sym-pill">{{ v.symbol }}</span>
                    <span class="shift-flow">
                      <span class="old-v">{{ v.old_verdict }}</span>
                      <span class="arrow">→</span>
                      <span class="new-v">{{ v.new_verdict }}</span>
                    </span>
                    <span class="row-right">
                      @if (v.price !== null) { ₹{{ v.price | number:'1.1-1' }} }
                    </span>
                  </div>
                }
              </div>
            }
          </div>

          <div class="cc-section">
            <div class="sec-head-row">
              <div class="sec-title">⚡ Fresh Corporate Catalysts ({{ d.fresh_catalysts.length }})</div>
              <button type="button" class="link-btn" (click)="go('/catalysts')">Radar →</button>
            </div>
            @if (d.fresh_catalysts.length === 0) {
              <div class="empty-msg">No fresh high-impact filings scanned yet.</div>
            } @else {
              <div class="list-stack">
                @for (c of d.fresh_catalysts.slice(0, 6); track c.symbol + c.title) {
                  <div class="cat-row clickable" (click)="openStock(c.symbol)">
                    <div class="cat-top">
                      <span class="sym-pill">{{ c.symbol }}</span>
                      <span class="cat-tier">{{ c.tier || c.category }}</span>
                      @if (c.total_score !== null) {
                        <span class="cat-score">Score {{ c.total_score }}</span>
                      }
                    </div>
                    <div class="cat-title">{{ c.title }}</div>
                  </div>
                }
              </div>
            }
          </div>
        </div>

        <!-- 5. Top Movers (Gainers & Losers) -->
        <div class="two-col">
          <div class="cc-section">
            <div class="sec-title">🚀 Top Gainers Today</div>
            @if (d.top_gainers.length === 0) {
              <div class="empty-msg">No live mover data available.</div>
            } @else {
              <div class="list-stack">
                @for (m of d.top_gainers.slice(0, 6); track m.symbol) {
                  <div class="list-row clickable" (click)="openStock(m.symbol)">
                    <span class="sym-pill">{{ m.symbol }}</span>
                    <span class="mover-name">{{ m.name }}</span>
                    <span class="mover-px">₹{{ m.ltp | number:'1.2-2' }}</span>
                    <span class="pos mover-chg">+{{ m.change_pct.toFixed(2) }}%</span>
                  </div>
                }
              </div>
            }
          </div>

          <div class="cc-section">
            <div class="sec-title">📉 Top Losers Today</div>
            @if (d.top_losers.length === 0) {
              <div class="empty-msg">No live mover data available.</div>
            } @else {
              <div class="list-stack">
                @for (m of d.top_losers.slice(0, 6); track m.symbol) {
                  <div class="list-row clickable" (click)="openStock(m.symbol)">
                    <span class="sym-pill">{{ m.symbol }}</span>
                    <span class="mover-name">{{ m.name }}</span>
                    <span class="mover-px">₹{{ m.ltp | number:'1.2-2' }}</span>
                    <span class="neg mover-chg">{{ m.change_pct.toFixed(2) }}%</span>
                  </div>
                }
              </div>
            }
          </div>
        </div>

      } @else if (loading()) {
        <div class="cc-loading">⏳ Loading today's command center briefing…</div>
      }
    </div>
  `,
  styles: [`
    .cc-wrap { padding: 16px 20px; max-width: 1320px; margin: 0 auto; display: flex; flex-direction: column; gap: 14px; }
    .cc-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
    .cc-title { margin: 0; font-size: 20px; font-weight: 700; color: var(--text-main); }
    .cc-sub { font-size: 12.5px; color: var(--text-muted); margin-top: 2px; }
    .cc-actions { display: flex; gap: 8px; flex-wrap: wrap; }
    .cc-quick-btn, .cc-refresh-btn {
      padding: 7px 12px; border-radius: 8px; font-size: 12.5px; font-weight: 600; cursor: pointer;
      background: var(--bg-card); color: var(--text-main); border: 1px solid var(--border-card);
    }
    .cc-refresh-btn { background: rgba(3, 105, 161, 0.14); color: var(--accent-blue); border-color: rgba(3, 105, 161, 0.35); }
    .cc-bulletin {
      display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-radius: 10px;
      background: var(--bg-card); border: 1px solid var(--border-card); font-size: 13px; color: var(--text-main);
    }
    .bul-badge { font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px; background: rgba(3,105,161,0.14); color: var(--accent-blue); white-space: nowrap; }
    .bul-text { line-height: 1.45; }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
    .kpi-card {
      background: var(--bg-card); border: 1px solid var(--border-card); border-radius: 12px;
      padding: 14px 16px; display: flex; flex-direction: column; gap: 6px;
    }
    .kpi-top { display: flex; justify-content: space-between; align-items: center; }
    .kpi-label { font-size: 12px; font-weight: 600; color: var(--text-muted); }
    .kpi-pct { font-size: 11.5px; font-weight: 700; color: var(--accent-blue); }
    .kpi-val { font-size: 22px; font-weight: 700; color: var(--text-main); line-height: 1.2; }
    .kpi-denom { font-size: 13px; font-weight: 500; color: var(--text-muted); }
    .kpi-sub { font-size: 11.5px; color: var(--text-muted); }
    .kpi-bar { height: 5px; border-radius: 999px; background: rgba(148,163,184,0.2); overflow: hidden; }
    .kpi-bar-fill { height: 100%; background: var(--accent-green); border-radius: 999px; }
    .posture-counts { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 2px; }
    .p-chip { font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 6px; }
    .p-buy { background: rgba(16,185,129,0.16); color: var(--accent-green); }
    .p-acc { background: rgba(56,189,248,0.16); color: var(--accent-blue); }
    .p-hold { background: rgba(245,158,11,0.16); color: var(--accent-amber); }
    .p-sell { background: rgba(239,68,68,0.16); color: var(--accent-red); }
    .posture-bar { display: flex; height: 6px; border-radius: 999px; overflow: hidden; margin-top: 4px; background: rgba(148,163,184,0.2); }
    .pb-buy { background: var(--accent-green); }
    .pb-acc { background: var(--accent-blue); }
    .pb-hold { background: var(--accent-amber); }
    .pb-sell { background: var(--accent-red); }
    .cc-section {
      background: var(--bg-card); border: 1px solid var(--border-card); border-radius: 12px; padding: 14px 16px;
    }
    .sec-head-row { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; }
    .sec-title { font-size: 14px; font-weight: 700; color: var(--text-main); margin-bottom: 10px; }
    .sec-head-row .sec-title { margin-bottom: 0; }
    .link-btn { background: transparent; border: none; color: var(--accent-blue); font-size: 12px; font-weight: 600; cursor: pointer; padding: 2px 6px; }
    .pulse-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; }
    .pulse-card {
      padding: 12px 14px; border-radius: 10px; border: 1px solid var(--border-card);
      background: rgba(148,163,184,0.06);
    }
    .pulse-up { border-left: 3px solid var(--accent-green); }
    .pulse-dn { border-left: 3px solid var(--accent-red); }
    .p-name { font-size: 12px; font-weight: 600; color: var(--text-muted); }
    .p-tkr { font-size: 10.5px; opacity: 0.7; }
    .p-lvl { font-size: 19px; font-weight: 700; color: var(--text-main); margin: 3px 0; }
    .p-chg { font-size: 12.5px; font-weight: 700; }
    .p-dt { font-size: 11px; font-weight: 400; color: var(--text-muted); }
    .picks-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 10px; }
    .pick-card {
      padding: 12px; border-radius: 10px; border: 1px solid var(--border-card);
      background: rgba(148,163,184,0.06); cursor: pointer; display: flex; flex-direction: column; gap: 8px;
      transition: border-color 0.15s, transform 0.15s;
    }
    .pick-card:hover { border-color: var(--accent-blue); transform: translateY(-1px); }
    .pick-top, .pick-mid { display: flex; justify-content: space-between; align-items: center; gap: 6px; }
    .pick-px { font-size: 14px; font-weight: 700; color: var(--text-main); }
    .pick-pat { font-size: 11.5px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .two-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }
    .list-stack { display: flex; flex-direction: column; gap: 6px; }
    .list-row {
      display: flex; align-items: center; gap: 10px; padding: 7px 10px; border-radius: 8px;
      background: rgba(148,163,184,0.06); font-size: 12.5px;
    }
    .clickable { cursor: pointer; transition: background 0.15s; }
    .clickable:hover { background: rgba(56,189,248,0.1); }
    .shift-flow { flex: 1; display: flex; align-items: center; gap: 6px; font-weight: 600; }
    .old-v { color: var(--text-muted); font-size: 11.5px; }
    .new-v { color: var(--accent-green); }
    .row-right { font-weight: 600; color: var(--text-main); }
    .cat-row { padding: 8px 10px; border-radius: 8px; background: rgba(148,163,184,0.06); display: flex; flex-direction: column; gap: 4px; }
    .cat-top { display: flex; align-items: center; gap: 8px; }
    .cat-tier { font-size: 10.5px; font-weight: 700; padding: 2px 7px; border-radius: 999px; background: rgba(245,158,11,0.16); color: var(--accent-amber); }
    .cat-score { margin-left: auto; font-size: 11px; font-weight: 700; color: var(--accent-blue); }
    .cat-title { font-size: 12px; color: var(--text-main); line-height: 1.35; }
    .mover-name { flex: 1; font-size: 12px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .mover-px { font-weight: 600; color: var(--text-main); }
    .mover-chg { font-weight: 700; min-width: 60px; text-align: right; }
    .pos { color: var(--accent-green); }
    .neg { color: var(--accent-red); }
    .sec-head-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .sec-breadth { display: flex; gap: 6px; flex-wrap: wrap; }
    .sb-pill { font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px; }
    .sb-up { background: rgba(16,185,129,0.14); color: var(--accent-green); }
    .sb-dn { background: rgba(239,68,68,0.14); color: var(--accent-red); }
    .sb-net { background: rgba(148,163,184,0.14); color: var(--text-main); }
    .p-pts { font-size: 11.5px; font-weight: 600; opacity: 0.85; margin-left: 3px; }
    .sector-sub-head {
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;
      margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border-card);
    }
    .sector-sub-title { font-size: 12.5px; font-weight: 700; color: var(--text-secondary); }
    .sector-sort-group { display: inline-flex; gap: 4px; }
    .sort-pill {
      padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; cursor: pointer;
      background: rgba(148,163,184,0.1); color: var(--text-muted); border: 1px solid var(--border-card);
    }
    .sort-pill.active { background: var(--tone-info-bg); color: var(--tone-info-fg); border-color: var(--tone-info-border); }
    .sector-idx-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(185px, 1fr)); gap: 8px; margin-top: 10px; }
    .sec-idx-card {
      padding: 9px 11px; border-radius: 9px; border: 1px solid var(--border-card);
      background: rgba(148,163,184,0.06); transition: transform 0.15s, border-color 0.15s;
    }
    .sec-idx-card:hover { transform: translateY(-1px); border-color: var(--accent-blue); }
    .sec-pos { border-left: 3px solid var(--accent-green); }
    .sec-neg { border-left: 3px solid var(--accent-red); }
    .sec-strong-pos { background: rgba(16,185,129,0.1); }
    .sec-strong-neg { background: rgba(239,68,68,0.1); }
    .sec-idx-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 12px; font-weight: 700; color: var(--text-main); }
    .sec-idx-bot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: var(--text-muted); margin-top: 4px; }
    .sec-idx-contrib { font-weight: 700; font-size: 10.5px; }
    .empty-msg, .cc-loading { font-size: 13px; color: var(--text-muted); padding: 12px 4px; }
    .cc-error { padding: 12px 16px; border-radius: 10px; background: rgba(239,68,68,0.12); color: var(--accent-red); font-size: 13px; }
  `]
})
export class CommandCenterComponent implements OnInit {
  private router = inject(Router);
  data = signal<CommandCenterResponse | null>(null);
  loading = signal(false);
  error = signal<string | null>(null);
  sectorSort = signal<'pct' | 'pts' | 'name'>('pct');

  sortedSectorIndices(d: CommandCenterResponse) {
    const list = [...(d.market_pulse?.sector_indices || [])];
    const mode = this.sectorSort();
    if (mode === 'pts') {
      return list.sort((a, b) => Math.abs(b.nifty_contribution_pts ?? -999) - Math.abs(a.nifty_contribution_pts ?? -999));
    }
    if (mode === 'name') {
      return list.sort((a, b) => (a.index_name || '').localeCompare(b.index_name || ''));
    }
    return list.sort((a, b) => (b.day_change_pct ?? -999) - (a.day_change_pct ?? -999));
  }

  ngOnInit(): void {
    this.load();
  }

  async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const resp = await fetch('/api/command-center');
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = (await resp.json()) as CommandCenterResponse;
      this.data.set(json);
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to load command center');
    } finally {
      this.loading.set(false);
    }
  }

  bulletinText(d: CommandCenterResponse): string | null {
    const b: any = d.market_bulletin;
    if (!b) return null;
    if (typeof b === 'string') return b.trim() || null;
    if (typeof b === 'object') {
      const summary = String(b.macro_summary || b.summary || '').trim();
      const sent = String(b.sentiment_label || '').trim();
      return sent && summary ? `[${sent}] ${summary}` : (summary || null);
    }
    return null;
  }

  coveragePct(d: CommandCenterResponse): number {
    const total = d.data_health.total_active_stocks || 0;
    if (!total) return 0;
    return Math.min(100, Math.round((d.data_health.analyzed_today_count / total) * 100));
  }

  shortTs(ts: string | null): string {
    if (!ts) return '—';
    return ts.replace('T', ' ').slice(0, 16);
  }

  openStock(symbol: string): void {
    stocksStore.selectSymbol(symbol);
  }

  go(path: string): void {
    void this.router.navigate([path]);
  }
}
