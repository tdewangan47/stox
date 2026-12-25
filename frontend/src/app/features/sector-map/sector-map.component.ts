/**
 * Sector & Sub-Sector Explorer:
 * Clean 3-column interactive visual hierarchy (Major Sector -> Sub-Sector Bars -> Stocks)
 * with a Left-to-Right SVG Flow Diagram showing how any stock spans multiple sub-sectors.
 */

import { Component, OnInit, OnDestroy, computed, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { stocksStore } from '../../core/stores/stocks.store';

export interface TaxonomyStockNode {
  symbol: string;
  name: string;
  raw_sector: string;
  major_sector: string;
  primary_sub_sector: string;
  sub_sectors: string[];
  is_multi_sub_sector: boolean;
  price: number | null;
  change_pct: number | null;
  verdict: string;
  score: number | null;
  has_analysis: boolean;
}

export interface TaxonomySubSector {
  name: string;
  stock_count: number;
  multi_count: number;
  bullish_count: number;
  stocks: TaxonomyStockNode[];
}

export interface TaxonomyMajorSector {
  id: string;
  name: string;
  icon: string;
  color: string;
  description: string;
  stock_count: number;
  sub_sector_count: number;
  multi_sub_sector_count: number;
  bullish_count: number;
  bearish_count: number;
  neutral_count: number;
  avg_score: number | null;
  sub_sectors: TaxonomySubSector[];
}

export interface SectorTaxonomyResponse {
  universe: string;
  summary: {
    total_stocks: number;
    major_sector_count: number;
    sub_sector_count: number;
    multi_sub_sector_stocks_count: number;
  };
  major_sectors: TaxonomyMajorSector[];
  multi_sub_sector_stocks: TaxonomyStockNode[];
}

interface FlowBranch {
  subName: string;
  y: number;
  peers: TaxonomyStockNode[];
  pathD: string;
}

@Component({
  selector: 'app-sector-map',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="sector-map-page">
      <!-- Page Header -->
      <div class="sm-header">
        <div class="sm-title-block">
          <h2 class="sm-title">🗺️ Sector &amp; Sub-Sector Explorer</h2>
          <p class="sm-subtitle">
            Pick a <strong>Major Sector</strong> &rarr; explore its <strong>Sub-Sectors</strong> &rarr; click any <strong>Stock</strong> to see its multi-sub-sector flow diagram.
          </p>
        </div>

        <div class="sm-controls">
          <div class="sm-universe-switch">
            <button
              type="button"
              class="uni-btn"
              [class.uni-active]="universe() === 'all_nse_catalog'"
              (click)="setUniverse('all_nse_catalog')"
            >
              🌐 All NSE
            </button>
            <button
              type="button"
              class="uni-btn"
              [class.uni-active]="universe() === 'analyzed'"
              (click)="setUniverse('analyzed')"
            >
              📊 Analyzed Only
            </button>
          </div>
          <button
            type="button"
            class="sm-sync-btn"
            [disabled]="syncRunning()"
            (click)="triggerSectorSync()"
          >
            {{ syncButtonLabel() }}
          </button>
          <input
            type="text"
            class="sm-search"
            placeholder="Search stock, sector, or sub-sector..."
            [ngModel]="searchQuery()"
            (ngModelChange)="searchQuery.set($event)"
          />
          <button
            type="button"
            class="sm-toggle-btn"
            [class.active]="multiOnly()"
            (click)="multiOnly.set(!multiOnly())"
          >
            🔗 Multi-Sub-Sector Only
          </button>
        </div>
      </div>

      <!-- Loading / Error -->
      @if (loading()) {
        <div class="sm-state-box">⏳ Loading Major Sector &amp; Sub-Sector taxonomy…</div>
      } @else if (error()) {
        <div class="sm-state-box sm-error">⚠️ {{ error() }}</div>
      } @else if (taxonomy(); as tax) {

        <!-- Compact KPI Strip -->
        <div class="sm-kpi-strip">
          <div class="sm-kpi-card">
            <span class="sm-kpi-label">Total Stocks</span>
            <span class="sm-kpi-value">{{ tax.summary.total_stocks }}</span>
          </div>
          <div class="sm-kpi-card">
            <span class="sm-kpi-label">Major Sectors</span>
            <span class="sm-kpi-value accent-sky">{{ tax.summary.major_sector_count }}</span>
          </div>
          <div class="sm-kpi-card">
            <span class="sm-kpi-label">Sub-Sectors</span>
            <span class="sm-kpi-value accent-purple">{{ tax.summary.sub_sector_count }}</span>
          </div>
          <div class="sm-kpi-card">
            <span class="sm-kpi-label">Multi-Sub-Sector Stocks</span>
            <span class="sm-kpi-value accent-green">{{ tax.summary.multi_sub_sector_stocks_count }}</span>
          </div>
        </div>

        <!-- SELECTED STOCK: CLEAN LEFT-TO-RIGHT SVG FLOW DIAGRAM -->
        @if (selectedStock(); as stk) {
          <div class="flow-card">
            <div class="flow-header">
              <div>
                <h3 class="flow-title">
                  🔗 {{ stk.symbol }} &mdash; {{ stk.name }}
                </h3>
                <div class="flow-sub">
                  Major Sector: <strong>{{ stk.major_sector }}</strong> &bull;
                  Operates across <strong>{{ stk.sub_sectors.length }}</strong> sub-sector{{ stk.sub_sectors.length === 1 ? '' : 's' }}
                </div>
              </div>
              <div class="flow-actions">
                <button type="button" class="open-modal-btn" (click)="openStockModal(stk.symbol)">
                  Open Full Analysis &rarr;
                </button>
                <button type="button" class="close-flow-btn" (click)="selectedStock.set(null)">
                  ✕ Close Flow
                </button>
              </div>
            </div>

            <div class="flow-svg-wrap">
              <svg
                class="flow-svg"
                [attr.viewBox]="'0 0 900 ' + flowSvgHeight()"
                preserveAspectRatio="xMidYMid meet"
              >
                <defs>
                  <linearGradient id="ribbonLeft" x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" [attr.stop-color]="activeMajorColor()" stop-opacity="0.7" />
                    <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.85" />
                  </linearGradient>
                  <linearGradient id="ribbonRight" x1="0%" y1="0%" x2="100%" y2="0%">
                    <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.85" />
                    <stop offset="100%" stop-color="#a855f7" stop-opacity="0.8" />
                  </linearGradient>
                </defs>

                <!-- Left Ribbon: Major Sector -> Stock -->
                <path
                  [attr.d]="leftRibbonPath()"
                  fill="none"
                  stroke="url(#ribbonLeft)"
                  stroke-width="4"
                />

                <!-- Right Ribbons: Stock -> Each Sub-Sector -->
                @for (b of flowBranches(); track b.subName) {
                  <path
                    [attr.d]="b.pathD"
                    fill="none"
                    stroke="url(#ribbonRight)"
                    stroke-width="3"
                    stroke-opacity="0.78"
                  />
                }

                <!-- Column 1 Node: Major Sector -->
                <g>
                  <rect
                    x="18"
                    [attr.y]="flowCenterY() - 26"
                    width="210"
                    height="52"
                    rx="10"
                    fill="rgba(15, 23, 42, 0.95)"
                    [attr.stroke]="activeMajorColor()"
                    stroke-width="2"
                  />
                  <text x="123" [attr.y]="flowCenterY() - 4" text-anchor="middle" class="svg-col-kicker">MAJOR SECTOR</text>
                  <text x="123" [attr.y]="flowCenterY() + 14" text-anchor="middle" class="svg-node-text">
                    {{ truncate(stk.major_sector, 24) }}
                  </text>
                </g>

                <!-- Column 2 Node: Selected Stock -->
                <g>
                  <rect
                    x="325"
                    [attr.y]="flowCenterY() - 30"
                    width="190"
                    height="60"
                    rx="12"
                    fill="rgba(56, 189, 248, 0.14)"
                    stroke="#38bdf8"
                    stroke-width="2.5"
                  />
                  <text x="420" [attr.y]="flowCenterY() - 6" text-anchor="middle" class="svg-stock-sym">{{ stk.symbol }}</text>
                  <text x="420" [attr.y]="flowCenterY() + 14" text-anchor="middle" class="svg-stock-sub">
                    {{ stk.verdict }} {{ stk.price !== null ? '· ₹' + stk.price : '' }}
                  </text>
                </g>

                <!-- Column 3 Nodes: Every Sub-Sector this Stock Works In -->
                @for (b of flowBranches(); track b.subName) {
                  <g class="svg-clickable" (click)="jumpToSubSector(stk.major_sector, b.subName)">
                    <rect
                      x="620"
                      [attr.y]="b.y - 20"
                      width="260"
                      height="40"
                      rx="9"
                      fill="rgba(168, 85, 247, 0.14)"
                      stroke="#a855f7"
                      stroke-width="1.6"
                    />
                    <text x="634" [attr.y]="b.y + 4" class="svg-branch-name">
                      {{ truncate(b.subName, 26) }}
                    </text>
                    <text x="866" [attr.y]="b.y + 4" text-anchor="end" class="svg-branch-peers">
                      {{ b.peers.length }} peers
                    </text>
                  </g>
                }
              </svg>
            </div>
          </div>
        }

        <!-- 3-COLUMN INTERACTIVE VISUAL EXPLORER -->
        <div class="explorer-3col">
          <!-- COLUMN 1: MAJOR SECTORS -->
          <div class="col-panel">
            <div class="col-header">
              <span class="col-title">1. Major Sectors</span>
              <span class="col-badge">{{ filteredMajorSectors().length }}</span>
            </div>
            <div class="col-scroll">
              @for (maj of filteredMajorSectors(); track maj.id) {
                <button
                  type="button"
                  class="major-row"
                  [class.major-row--active]="activeMajor()?.id === maj.id"
                  [style.border-left-color]="maj.color"
                  (click)="selectMajor(maj)"
                >
                  <div class="mr-top">
                    <span class="mr-name">{{ maj.icon }} {{ maj.name }}</span>
                    <span class="mr-count" [style.color]="maj.color">{{ maj.stock_count }}</span>
                  </div>
                  <div class="mr-bar-track">
                    <div
                      class="mr-bar-fill"
                      [style.width.%]="majorPct(maj.stock_count)"
                      [style.background]="maj.color"
                    ></div>
                  </div>
                  <div class="mr-meta">
                    <span>{{ maj.sub_sector_count }} sub-sectors</span>
                    <span>&bull;</span>
                    <span class="accent-purple">{{ maj.multi_sub_sector_count }} multi</span>
                  </div>
                </button>
              }
            </div>
          </div>

          <!-- COLUMN 2: SUB-SECTORS (HORIZONTAL BAR CHART) -->
          <div class="col-panel">
            <div class="col-header">
              <span class="col-title">
                2. Sub-Sectors
                @if (activeMajor(); as am) {
                  <span class="col-sub-hint">in {{ am.name }}</span>
                }
              </span>
              @if (selectedSubSectorName()) {
                <button type="button" class="clear-mini-btn" (click)="selectedSubSectorName.set(null)">All</button>
              }
            </div>
            <div class="col-scroll">
              @if (visibleSubSectors().length === 0) {
                <div class="muted-note">Select a Major Sector on the left.</div>
              }
              @for (sub of visibleSubSectors(); track sub.name) {
                <button
                  type="button"
                  class="sub-row"
                  [class.sub-row--active]="selectedSubSectorName() === sub.name"
                  (click)="toggleSubSector(sub.name)"
                >
                  <div class="sr-top">
                    <span class="sr-name">{{ sub.name }}</span>
                    <span class="sr-count">{{ sub.stock_count }}</span>
                  </div>
                  <div class="sr-bar-track">
                    <div
                      class="sr-bar-fill"
                      [style.width.%]="subPct(sub.stock_count)"
                      [style.background]="activeMajorColor()"
                    ></div>
                  </div>
                  <div class="sr-meta">
                    @if (sub.multi_count > 0) {
                      <span class="accent-purple">🔗 {{ sub.multi_count }} multi-sub-sector</span>
                    } @else {
                      <span>Single-segment focus</span>
                    }
                    @if (sub.bullish_count > 0) {
                      <span class="accent-green">{{ sub.bullish_count }} bullish</span>
                    }
                  </div>
                </button>
              }
            </div>
          </div>

          <!-- COLUMN 3: STOCKS IN SELECTED SUB-SECTOR -->
          <div class="col-panel">
            <div class="col-header">
              <span class="col-title">
                3. Stocks
                <span class="col-sub-hint">
                  ({{ selectedSubSectorName() || activeMajor()?.name || 'All' }})
                </span>
              </span>
              <span class="col-badge">{{ visibleStocks().length }}</span>
            </div>
            <div class="col-scroll">
              @for (stk of visibleStocks(); track stk.symbol) {
                <div
                  class="stock-row-card"
                  [class.stock-row-card--active]="selectedStock()?.symbol === stk.symbol"
                  (click)="selectStock(stk)"
                >
                  <div class="stock-row-top">
                    <div class="stock-row-id">
                      <span class="sym-tag" [attr.data-stock-symbol]="stk.symbol">{{ stk.symbol }}</span>
                      <span class="stk-name">{{ truncate(stk.name, 26) }}</span>
                    </div>
                    <span class="verdict-chip" [ngClass]="'verdict-' + stk.verdict.toLowerCase()">
                      {{ stk.verdict }}
                    </span>
                  </div>
                  <div class="stock-sub-pills">
                    @for (sub of stk.sub_sectors; track sub) {
                      <span class="sub-pill" [class.sub-pill-multi]="stk.is_multi_sub_sector">{{ sub }}</span>
                    }
                  </div>
                </div>
              }
              @if (visibleStocks().length === 0) {
                <div class="muted-note">No stocks match the current filter.</div>
              }
            </div>
          </div>
        </div>
      }
    </div>
  `,
  styles: [`
    .sector-map-page {
      padding: 16px 20px 36px 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      color: #f1f5f9;
    }

    .sm-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: 12px;
    }
    .sm-title { margin: 0; font-family: 'Outfit', sans-serif; font-size: 1.3rem; font-weight: 700; color: #f8fafc; }
    .sm-subtitle { margin: 4px 0 0 0; font-size: 0.8rem; color: #94a3b8; }

    .sm-controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    .sm-universe-switch {
      display: inline-flex;
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 8px;
      padding: 2px;
      gap: 2px;
    }
    .uni-btn {
      background: transparent;
      border: none;
      color: #94a3b8;
      border-radius: 6px;
      padding: 6px 10px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
    }
    .uni-active { background: rgba(56, 189, 248, 0.2); color: #38bdf8; }
    .sm-sync-btn {
      background: rgba(16, 185, 129, 0.16);
      border: 1px solid rgba(16, 185, 129, 0.4);
      color: #34d399;
      border-radius: 8px;
      padding: 7px 11px;
      font-size: 0.76rem;
      font-weight: 600;
      cursor: pointer;
    }
    .sm-sync-btn:disabled { opacity: 0.65; cursor: wait; }
    .sm-search {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 8px;
      padding: 7px 11px;
      color: #f1f5f9;
      font-size: 0.8rem;
      min-width: 230px;
    }
    .sm-toggle-btn {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(168, 85, 247, 0.35);
      color: #c084fc;
      border-radius: 8px;
      padding: 7px 11px;
      font-size: 0.76rem;
      font-weight: 600;
      cursor: pointer;
    }
    .sm-toggle-btn.active { background: rgba(168, 85, 247, 0.25); border-color: #a855f7; color: #f3e8ff; }

    .sm-kpi-strip {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 10px;
    }
    .sm-kpi-card {
      background: rgba(18, 26, 43, 0.72);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 10px;
      padding: 10px 14px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .sm-kpi-label { font-size: 0.68rem; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.4px; }
    .sm-kpi-value { font-size: 1.2rem; font-weight: 700; font-family: 'JetBrains Mono', monospace; }
    .accent-sky { color: #38bdf8; }
    .accent-purple { color: #c084fc; }
    .accent-green { color: #34d399; }

    .sm-state-box {
      padding: 36px;
      text-align: center;
      background: rgba(18, 26, 43, 0.6);
      border-radius: 12px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      color: #cbd5e1;
    }
    .sm-error { color: #f87171; border-color: rgba(239, 68, 68, 0.35); }

    /* Left-to-Right Stock Flow Card */
    .flow-card {
      background: rgba(18, 26, 43, 0.82);
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 12px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .flow-header { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .flow-title { margin: 0; font-size: 0.98rem; font-weight: 700; color: #f8fafc; }
    .flow-sub { font-size: 0.75rem; color: #94a3b8; margin-top: 2px; }
    .flow-actions { display: flex; gap: 8px; }
    .open-modal-btn {
      background: rgba(56, 189, 248, 0.18);
      border: 1px solid rgba(56, 189, 248, 0.45);
      color: #38bdf8;
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 0.75rem;
      font-weight: 600;
      cursor: pointer;
    }
    .close-flow-btn {
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.12);
      color: #cbd5e1;
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 0.75rem;
      cursor: pointer;
    }
    .flow-svg-wrap {
      background: rgba(9, 13, 24, 0.7);
      border-radius: 10px;
      border: 1px solid rgba(255, 255, 255, 0.06);
      padding: 8px;
      overflow-x: auto;
    }
    .flow-svg { width: 100%; height: auto; min-width: 680px; display: block; }
    .svg-clickable { cursor: pointer; }
    .svg-col-kicker { fill: #94a3b8; font-size: 9px; font-weight: 700; letter-spacing: 0.6px; }
    .svg-node-text { fill: #f8fafc; font-size: 12px; font-weight: 700; font-family: 'Outfit', sans-serif; }
    .svg-stock-sym { fill: #38bdf8; font-size: 16px; font-weight: 700; font-family: 'JetBrains Mono', monospace; }
    .svg-stock-sub { fill: #cbd5e1; font-size: 10.5px; font-family: 'JetBrains Mono', monospace; }
    .svg-branch-name { fill: #f1f5f9; font-size: 11.5px; font-weight: 600; }
    .svg-branch-peers { fill: #c084fc; font-size: 10px; font-family: 'JetBrains Mono', monospace; }

    /* 3-Column Interactive Explorer */
    .explorer-3col {
      display: grid;
      grid-template-columns: minmax(250px, 1fr) minmax(280px, 1.15fr) minmax(300px, 1.25fr);
      gap: 14px;
      align-items: start;
    }
    @media (max-width: 1100px) {
      .explorer-3col { grid-template-columns: 1fr; }
    }

    .col-panel {
      background: rgba(18, 26, 43, 0.75);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 12px;
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .col-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-bottom: 6px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.07);
    }
    .col-title { font-size: 0.85rem; font-weight: 700; color: #f8fafc; }
    .col-sub-hint { font-weight: 500; color: #38bdf8; font-size: 0.76rem; margin-left: 4px; }
    .col-badge {
      font-size: 0.7rem;
      font-family: 'JetBrains Mono', monospace;
      padding: 2px 7px;
      border-radius: 8px;
      background: rgba(56, 189, 248, 0.14);
      color: #38bdf8;
    }
    .clear-mini-btn {
      background: rgba(56, 189, 248, 0.14);
      border: 1px solid rgba(56, 189, 248, 0.35);
      color: #38bdf8;
      border-radius: 6px;
      padding: 2px 8px;
      font-size: 0.7rem;
      cursor: pointer;
    }
    .col-scroll {
      display: flex;
      flex-direction: column;
      gap: 7px;
      max-height: 560px;
      overflow-y: auto;
      padding-right: 4px;
    }

    /* Column 1: Major Sector Rows */
    .major-row {
      width: 100%;
      text-align: left;
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.07);
      border-left-width: 3px;
      border-radius: 8px;
      padding: 9px 10px;
      color: #f1f5f9;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 5px;
    }
    .major-row:hover { background: rgba(255, 255, 255, 0.06); }
    .major-row--active {
      background: rgba(56, 189, 248, 0.12);
      border-color: rgba(56, 189, 248, 0.45);
    }
    .mr-top, .sr-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .mr-name { font-size: 0.82rem; font-weight: 700; }
    .mr-count, .sr-count { font-size: 0.78rem; font-weight: 700; font-family: 'JetBrains Mono', monospace; }
    .mr-bar-track, .sr-bar-track {
      height: 5px;
      background: rgba(255, 255, 255, 0.07);
      border-radius: 4px;
      overflow: hidden;
    }
    .mr-bar-fill, .sr-bar-fill { height: 100%; border-radius: 4px; }
    .mr-meta, .sr-meta { display: flex; gap: 8px; font-size: 0.69rem; color: #94a3b8; }

    /* Column 2: Sub-Sector Horizontal Bar Rows */
    .sub-row {
      width: 100%;
      text-align: left;
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.07);
      border-radius: 8px;
      padding: 8px 10px;
      color: #f1f5f9;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 5px;
    }
    .sub-row:hover { border-color: rgba(56, 189, 248, 0.35); }
    .sub-row--active {
      background: rgba(56, 189, 248, 0.14);
      border-color: #38bdf8;
    }
    .sr-name { font-size: 0.79rem; font-weight: 600; color: #e2e8f0; }

    /* Column 3: Stock Cards */
    .stock-row-card {
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 8px;
      padding: 8px 10px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .stock-row-card:hover { border-color: rgba(56, 189, 248, 0.45); }
    .stock-row-card--active {
      background: rgba(56, 189, 248, 0.12);
      border-color: #38bdf8;
    }
    .stock-row-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .stock-row-id { display: flex; align-items: center; gap: 7px; }
    .sym-tag { font-weight: 700; font-size: 0.8rem; color: #38bdf8; font-family: 'JetBrains Mono', monospace; }
    .stk-name { font-size: 0.73rem; color: #cbd5e1; }
    .stock-sub-pills { display: flex; flex-wrap: wrap; gap: 4px; }
    .sub-pill {
      font-size: 0.65rem;
      padding: 2px 6px;
      border-radius: 5px;
      background: rgba(56, 189, 248, 0.12);
      color: #7dd3fc;
    }
    .sub-pill-multi {
      background: rgba(168, 85, 247, 0.18);
      color: #d8b4fe;
      border: 1px solid rgba(168, 85, 247, 0.3);
    }
    .verdict-chip {
      font-size: 0.63rem;
      font-weight: 700;
      padding: 2px 6px;
      border-radius: 5px;
      text-transform: uppercase;
    }
    .verdict-buy, .verdict-accumulate { background: rgba(16, 185, 129, 0.2); color: #34d399; }
    .verdict-hold { background: rgba(100, 116, 139, 0.22); color: #cbd5e1; }
    .verdict-sell, .verdict-reduce { background: rgba(239, 68, 68, 0.2); color: #f87171; }
    .muted-note { font-size: 0.75rem; color: #64748b; padding: 12px 4px; }
  `]
})
export class SectorMapComponent implements OnInit, OnDestroy {
  taxonomy = signal<SectorTaxonomyResponse | null>(null);
  loading = signal<boolean>(true);
  error = signal<string | null>(null);

  universe = signal<'all_nse_catalog' | 'analyzed'>('all_nse_catalog');
  searchQuery = signal<string>('');
  multiOnly = signal<boolean>(false);

  syncRunning = signal<boolean>(false);
  syncProgressText = signal<string>('');
  private syncPollTimer: any = null;

  selectedMajorId = signal<string | null>(null);
  selectedSubSectorName = signal<string | null>(null);
  selectedStock = signal<TaxonomyStockNode | null>(null);

  syncButtonLabel = computed<string>(() => {
    if (this.syncRunning()) {
      return this.syncProgressText() || '⏳ Syncing NSE Sectors…';
    }
    return '🔄 Sync NSE & BSE';
  });

  ngOnInit(): void {
    this.loadTaxonomy();
    this.checkSyncStatus();
  }

  ngOnDestroy(): void {
    if (this.syncPollTimer) {
      clearInterval(this.syncPollTimer);
      this.syncPollTimer = null;
    }
  }

  setUniverse(u: 'all_nse_catalog' | 'analyzed'): void {
    if (this.universe() === u) return;
    this.universe.set(u);
    this.selectedSubSectorName.set(null);
    this.selectedStock.set(null);
    this.loadTaxonomy();
  }

  loadTaxonomy(): void {
    this.loading.set(true);
    this.error.set(null);
    fetch(`/api/sector-taxonomy?universe=${this.universe()}`)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((data: SectorTaxonomyResponse) => {
        this.taxonomy.set(data);
        if (!this.selectedMajorId() && data.major_sectors?.length) {
          this.selectedMajorId.set(data.major_sectors[0].id);
        }
        this.loading.set(false);
      })
      .catch((err) => {
        this.error.set(err?.message || 'Failed to load sector taxonomy');
        this.loading.set(false);
      });
  }

  selectMajor(maj: TaxonomyMajorSector): void {
    this.selectedMajorId.set(maj.id);
    this.selectedSubSectorName.set(null);
  }

  toggleSubSector(name: string): void {
    this.selectedSubSectorName.set(this.selectedSubSectorName() === name ? null : name);
  }

  selectStock(stk: TaxonomyStockNode): void {
    this.selectedStock.set(stk);
  }

  jumpToSubSector(majorName: string, subName: string): void {
    const tax = this.taxonomy();
    if (!tax) return;
    const maj = tax.major_sectors.find((m) => m.name === majorName);
    if (maj) {
      this.selectedMajorId.set(maj.id);
      this.selectedSubSectorName.set(subName);
    }
  }

  openStockModal(symbol: string): void {
    stocksStore.selectSymbol(symbol);
  }

  truncate(text: string, maxLen: number): string {
    if (!text) return '';
    return text.length > maxLen ? text.slice(0, maxLen - 1) + '…' : text;
  }

  filteredMajorSectors = computed<TaxonomyMajorSector[]>(() => {
    const tax = this.taxonomy();
    if (!tax) return [];
    const q = this.searchQuery().trim().toLowerCase();
    const onlyMulti = this.multiOnly();

    return tax.major_sectors.filter((m) => {
      if (onlyMulti && m.multi_sub_sector_count === 0) return false;
      if (!q) return true;
      if (m.name.toLowerCase().includes(q)) return true;
      return m.sub_sectors.some(
        (sub) =>
          sub.name.toLowerCase().includes(q) ||
          sub.stocks.some(
            (s) => s.symbol.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)
          )
      );
    });
  });

  activeMajor = computed<TaxonomyMajorSector | null>(() => {
    const list = this.filteredMajorSectors();
    if (!list.length) return null;
    const id = this.selectedMajorId();
    return list.find((m) => m.id === id) || list[0];
  });

  activeMajorColor = computed<string>(() => this.activeMajor()?.color || '#38bdf8');

  majorPct(count: number): number {
    const list = this.filteredMajorSectors();
    const max = Math.max(1, ...list.map((m) => m.stock_count));
    return Math.max(6, Math.round((count / max) * 100));
  }

  visibleSubSectors = computed<TaxonomySubSector[]>(() => {
    const maj = this.activeMajor();
    if (!maj) return [];
    const q = this.searchQuery().trim().toLowerCase();
    const onlyMulti = this.multiOnly();

    return maj.sub_sectors.filter((sub) => {
      if (onlyMulti && sub.multi_count === 0) return false;
      if (!q || maj.name.toLowerCase().includes(q)) return true;
      if (sub.name.toLowerCase().includes(q)) return true;
      return sub.stocks.some(
        (s) => s.symbol.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)
      );
    });
  });

  subPct(count: number): number {
    const list = this.visibleSubSectors();
    const max = Math.max(1, ...list.map((s) => s.stock_count));
    return Math.max(8, Math.round((count / max) * 100));
  }

  visibleStocks = computed<TaxonomyStockNode[]>(() => {
    const maj = this.activeMajor();
    if (!maj) return [];
    const subName = this.selectedSubSectorName();
    const q = this.searchQuery().trim().toLowerCase();
    const onlyMulti = this.multiOnly();

    const map = new Map<string, TaxonomyStockNode>();
    const sourceSubs = subName
      ? maj.sub_sectors.filter((s) => s.name === subName)
      : maj.sub_sectors;

    for (const sub of sourceSubs) {
      for (const stk of sub.stocks) {
        if (onlyMulti && !stk.is_multi_sub_sector) continue;
        if (
          q &&
          !maj.name.toLowerCase().includes(q) &&
          !stk.symbol.toLowerCase().includes(q) &&
          !stk.name.toLowerCase().includes(q) &&
          !stk.sub_sectors.some((x) => x.toLowerCase().includes(q))
        ) {
          continue;
        }
        map.set(stk.symbol, stk);
      }
    }
    return Array.from(map.values());
  });

  // Left-to-Right SVG Flow Diagram geometry
  flowSvgHeight = computed<number>(() => {
    const n = this.selectedStock()?.sub_sectors.length || 1;
    return Math.max(150, 44 + n * 52);
  });

  flowCenterY = computed<number>(() => Math.round(this.flowSvgHeight() / 2));

  leftRibbonPath = computed<string>(() => {
    const cy = this.flowCenterY();
    return `M 228 ${cy} C 276 ${cy}, 276 ${cy}, 325 ${cy}`;
  });

  flowBranches = computed<FlowBranch[]>(() => {
    const stk = this.selectedStock();
    const tax = this.taxonomy();
    if (!stk || !tax) return [];

    const subs = stk.sub_sectors;
    const h = this.flowSvgHeight();
    const cy = this.flowCenterY();
    const topPad = 36;
    const step = subs.length > 1 ? (h - topPad * 2) / (subs.length - 1) : 0;

    const peersBySub = new Map<string, TaxonomyStockNode[]>();
    for (const maj of tax.major_sectors) {
      for (const sub of maj.sub_sectors) {
        const list = peersBySub.get(sub.name) || [];
        for (const s of sub.stocks) {
          if (s.symbol !== stk.symbol && !list.some((x) => x.symbol === s.symbol)) {
            list.push(s);
          }
        }
        peersBySub.set(sub.name, list);
      }
    }

    return subs.map((subName, idx) => {
      const y = Math.round(subs.length > 1 ? topPad + idx * step : cy);
      const pathD = `M 515 ${cy} C 568 ${cy}, 568 ${y}, 620 ${y}`;
      return {
        subName,
        y,
        peers: peersBySub.get(subName) || [],
        pathD,
      };
    });
  });

  triggerSectorSync(): void {
    this.syncRunning.set(true);
    this.syncProgressText.set('⏳ Starting NSE sector sync…');
    fetch('/api/sector-taxonomy/enrich', {
      method: 'POST',
      headers: { 'X-Stox-Request': '1' },
    })
      .then((r) => r.json())
      .then(() => this.startSyncPolling())
      .catch(() => {
        this.syncRunning.set(false);
        this.syncProgressText.set('');
      });
  }

  private checkSyncStatus(): void {
    fetch('/api/sector-taxonomy/enrich-status')
      .then((r) => (r.ok ? r.json() : null))
      .then((st) => {
        if (st?.running) {
          this.syncRunning.set(true);
          this.updateSyncLabel(st);
          this.startSyncPolling();
        }
      })
      .catch(() => {});
  }

  private startSyncPolling(): void {
    if (this.syncPollTimer) clearInterval(this.syncPollTimer);
    this.syncPollTimer = setInterval(() => {
      fetch('/api/sector-taxonomy/enrich-status')
        .then((r) => (r.ok ? r.json() : null))
        .then((st) => {
          if (!st) return;
          this.updateSyncLabel(st);
          if (!st.running) {
            clearInterval(this.syncPollTimer);
            this.syncPollTimer = null;
            this.syncRunning.set(false);
            this.syncProgressText.set('');
            this.loadTaxonomy();
          }
        })
        .catch(() => {});
    }, 2500);
  }

  private updateSyncLabel(st: any): void {
    if (st.phase === 'exchange_masters') {
      this.syncProgressText.set('⏳ Fetching NSE & BSE exchange lists…');
    } else if (st.phase === 'nse_indices') {
      this.syncProgressText.set('⏳ Fetching NSE sectoral indices…');
    } else if (st.total > 0) {
      this.syncProgressText.set(`⏳ Syncing ${st.processed}/${st.total} (${st.updated} updated)`);
    } else {
      this.syncProgressText.set('⏳ Syncing NSE & BSE…');
    }
  }
}
