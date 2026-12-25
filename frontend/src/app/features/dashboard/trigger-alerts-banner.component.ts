/**
 * Automated Breakout Trigger-Crossed Alerts Banner:
 * Replaces manual monitoring of "daily close above Rs. X" triggers by automatically
 * flagging every stock whose daily close or live LTP crossed above its pivot trigger,
 * scored by next-day follow-through quality (CLV, RVOL, proximity, EMA 5>13>26, delivery).
 *
 * Strictly Read-Only Advisory — no order placement or guaranteed returns.
 */

import { Component, OnInit, OnDestroy, TemplateRef, ViewChild, computed, effect, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ApiService } from '../../core/services/api.service';
import { wsService } from '../../core/services/ws.service';
import { TriggerCrossAlert, TriggerCrossResponse } from '../../core/models/stock.model';
import { stocksStore } from '../../core/stores/stocks.store';
import { StoxGridComponent, StoxGridColumn } from '../../shared/data-grid/stox-grid.component';
import { PatternGlyphComponent } from '../../shared/ui/pattern-glyph.component';

type TriggerFilter = 'ALL' | 'CONFIRMED_DAILY_CLOSE' | 'INTRADAY_TRIGGER_CROSSED' | 'HIGH_FT';

@Component({
  selector: 'app-trigger-alerts-banner',
  standalone: true,
  imports: [CommonModule, StoxGridComponent, PatternGlyphComponent],
  template: `
    <!-- Cell templates placed outside *ngIf so @ViewChild(..., { static: true }) resolves -->
    <ng-template #idxTpl let-i="index"><span class="col-num">{{ i + 1 }}</span></ng-template>

    <ng-template #symTpl let-a>
      <div class="trig-sym-cell">
        <button type="button" class="sym-pill sym-pill--green">{{ a.symbol }} ↗</button>
        <span class="trig-sec" *ngIf="a.sector">{{ a.sector }}</span>
      </div>
    </ng-template>

    <ng-template #statusTpl let-a>
      <div class="trig-status-cell">
        <span class="trig-action-pill" [ngClass]="actionPillClass(a)">{{ a.action_flag }}</span>
        <small class="trig-sub-mode">
          {{ a.status === 'CONFIRMED_DAILY_CLOSE' ? 'Daily Close Confirmed' : 'Live Intraday Cross' }}
        </small>
      </div>
    </ng-template>

    <ng-template #trigTpl let-a>
      <div class="trig-px-cell col-mono">
        <span>
          <span class="trig-chip">Rs.{{ a.trigger_price | number:'1.2-2' }}</span>
          <span class="trig-arrow">→</span>
          <strong class="accent-green">Rs.{{ a.current_price | number:'1.2-2' }}</strong>
        </span>
        <small class="trig-crossed-pct">+{{ a.crossed_by_pct | number:'1.1-1' }}% above trigger</small>
      </div>
    </ng-template>

    <ng-template #tgtTpl let-a>
      <div class="trig-tgt-cell col-mono">
        <strong class="accent-green">Rs.{{ a.target_price | number:'1.2-2' }}</strong>
        <span class="upside-pill">+{{ a.profit_potential_pct | number:'1.1-1' }}% (~Rs.{{ a.est_profit_per_1lakh | number:'1.0-0' }}/1L)</span>
      </div>
    </ng-template>

    <ng-template #slTpl let-a>
      <div class="trig-sl-cell col-mono">
        <span class="sl-chip">Rs.{{ a.stop_loss | number:'1.2-2' }}</span>
        <span class="rr-pill">{{ a.rr_ratio | number:'1.1-1' }}x R:R</span>
      </div>
    </ng-template>

    <ng-template #ftTpl let-a>
      <div class="trig-ft-cell">
        <span class="score-pill" [class.high-score]="a.follow_through_score >= 75" [class.ft-low]="a.follow_through_score < 55">
          {{ a.follow_through_score }}/100 · {{ a.follow_through_grade }}
        </span>
        <div class="micro-tags">
          <span class="micro-tag" [class.micro-tag--good]="a.clv_pct >= 65">CLV {{ a.clv_pct }}%</span>
          <span class="micro-tag" [class.micro-tag--good]="a.rvol >= 1.5">Vol {{ a.rvol | number:'1.1-1' }}x</span>
          <span class="micro-tag micro-tag--good" *ngIf="a.ema_aligned">EMA 5&gt;13&gt;26</span>
        </div>
      </div>
    </ng-template>

    <ng-template #patTpl let-a>
      <div class="trig-pat-flex">
        <app-pattern-glyph [pattern]="a.pattern_name" direction="Bullish" [width]="40" [height]="28"></app-pattern-glyph>
        <div class="trig-pat-cell">
          <span class="trig-pat-name">{{ a.pattern_name }}</span>
          <span class="proj-line" *ngIf="a.cautions.length > 0; else goodChecks">⚠️ {{ a.cautions[0] }}</span>
          <ng-template #goodChecks>
            <span class="proj-line" *ngIf="a.checklist.length > 0">{{ a.checklist.slice(0, 3).join(' • ') }}</span>
          </ng-template>
        </div>
      </div>
    </ng-template>

    <div class="stox-banner-wrap">
      <div class="stox-banner-card stox-banner-card--emerald">
        <div class="stox-banner-header">
          <div class="stox-banner-title-block">
            <span class="stox-banner-icon accent-green">🚨</span>
            <div>
              <div class="stox-banner-heading">
                Automated Trigger-Crossed Alerts (Auto-Monitored)
                <span class="trig-badge-count" *ngIf="!loading() && data()">
                  {{ filteredAlerts().length }} Crossed
                </span>
                <span class="trig-badge-hq" *ngIf="!loading() && (data()?.high_quality_count ?? 0) > 0">
                  🎯 {{ data()?.high_quality_count }} High Follow-Through
                </span>
              </div>
              <div class="stox-banner-sub">
                System automatically watches every stock's breakout trigger vs daily close &amp; live LTP
                <span *ngIf="data() as d">
                  &bull; Monitoring <strong>{{ d.total_monitored }}</strong> triggers ({{ d.watching_near_count }} within 1.5% below)
                </span>
              </div>
            </div>
          </div>

          <div class="stox-banner-controls">
            <div class="stox-filter-pills">
              <button type="button" class="stox-filter-pill pill-acc" [class.active]="scope() === 'universe'" (click)="setScope('universe')" title="Show only alerts matching your active sidebar filters (Tags, Sector, Verdict, Search)">
                Current Filter
              </button>
              <button type="button" class="stox-filter-pill pill-acc" [class.active]="scope() === 'monitored'" (click)="setScope('monitored')" title="Show alerts across all monitored stocks">
                All Monitored
              </button>
            </div>
            <button type="button" class="stox-banner-toggle stox-banner-toggle--emerald" (click)="load()" [disabled]="loading()">
              {{ loading() ? '⏳' : '↻' }} Refresh
            </button>
            <button type="button" class="stox-banner-toggle stox-banner-toggle--emerald" (click)="collapsed.update(v => !v)">
              {{ collapsed() ? '▼ Show' : '▲ Hide' }}
            </button>
          </div>
        </div>

        <div class="stox-banner-body" *ngIf="!collapsed()">
          <div class="stox-filter-bar">
            <div class="stox-filter-pills">
              <button type="button" class="stox-filter-pill" [class.active]="filter() === 'ALL'" (click)="filter.set('ALL')">
                All Crossed <span>{{ allAlerts().length }}</span>
              </button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="filter() === 'CONFIRMED_DAILY_CLOSE'" (click)="filter.set('CONFIRMED_DAILY_CLOSE')">
                ✅ Confirmed Daily Close <span>{{ confirmedCount() }}</span>
              </button>
              <button type="button" class="stox-filter-pill pill-acc" [class.active]="filter() === 'INTRADAY_TRIGGER_CROSSED'" (click)="filter.set('INTRADAY_TRIGGER_CROSSED')">
                ⚡ Live Intraday Cross <span>{{ intradayCount() }}</span>
              </button>
              <button type="button" class="stox-filter-pill pill-acc" [class.active]="filter() === 'HIGH_FT'" (click)="filter.set('HIGH_FT')">
                🎯 High Follow-Through ≥75 <span>{{ highQualityCount() }}</span>
              </button>
              <button type="button" class="stox-filter-pill pill-buy" [class.active]="emaAlignedOnly()" (click)="emaAlignedOnly.update(v => !v)">
                📈 EMA 5&gt;13&gt;26
              </button>
            </div>
            <select class="stox-filter-select" [value]="sectorFilter()" (change)="onSectorChange($event)" title="Filter by Sector">
              <option value="ALL">All Sectors</option>
              <option *ngFor="let sec of availableSectors()" [value]="sec">{{ sec }}</option>
            </select>
            <div class="stox-filter-search-wrap">
              <input
                type="text"
                class="stox-filter-search"
                [value]="searchQuery()"
                (input)="onSearchInput($event)"
                placeholder="Filter symbol, pattern…"
              />
              <button type="button" class="stox-filter-clear" *ngIf="searchQuery()" (click)="searchQuery.set('')" title="Clear">✕</button>
            </div>
          </div>

          <div class="trig-loading" *ngIf="loading() && allAlerts().length === 0">
            Scanning monitored breakout triggers against daily closes &amp; live quotes…
          </div>

          <div class="trig-empty" *ngIf="!loading() && filteredAlerts().length === 0">
            No monitored stocks have crossed above their breakout triggers right now
            <span *ngIf="data()?.watching_near_count"> ({{ data()?.watching_near_count }} stocks are within 1.5% below trigger — watch list active).</span>
          </div>

          @if (filteredAlerts().length > 0) {
            <app-stox-grid
              [data]="filteredAlerts()"
              [columns]="columns"
              [maxVisibleRows]="8"
              [rowHeightPx]="56"
              [clickable]="true"
              [rowSymbolFn]="rowSymbolFn"
              (rowClick)="openDetail($event)"
            ></app-stox-grid>
          }

          <div class="stox-banner-tip stox-banner-tip--emerald">
            💡 <strong>Follow-Through Filter:</strong> High scores (≥75) require strong close near the high (CLV ≥60%), expanding volume (RVOL), fresh proximity (≤4% above trigger), and EMA 5&gt;13&gt;26 alignment to filter out bull traps. Advisory research only — no strategy guarantees next-day price gains.
          </div>
        </div>
      </div>
    </div>
  `,
  styles: [`
    .trig-pat-flex {
      display: flex;
      align-items: center;
      gap: 9px;
    }
    .trig-badge-count {
      background: var(--tone-success-bg, rgba(16, 185, 129, 0.2));
      border: 1px solid var(--tone-success-border, rgba(16, 185, 129, 0.4));
      color: var(--tone-success-fg, #34d399);
      padding: 1px 8px;
      border-radius: 999px;
      font-size: 0.7rem;
      font-weight: 700;
    }
    .trig-badge-hq {
      background: var(--tone-info-bg, rgba(56, 189, 248, 0.16));
      border: 1px solid var(--tone-info-border, rgba(56, 189, 248, 0.4));
      color: var(--tone-info-fg, #7dd3fc);
      padding: 1px 8px;
      border-radius: 999px;
      font-size: 0.7rem;
      font-weight: 700;
    }
    .trig-loading, .trig-empty {
      padding: 14px 4px;
      font-size: 0.8rem;
      color: #94a3b8;
    }
    .trig-sym-cell, .trig-status-cell, .trig-px-cell, .trig-tgt-cell, .trig-sl-cell, .trig-ft-cell, .trig-pat-cell {
      display: flex;
      flex-direction: column;
      gap: 3px;
      font-size: 0.75rem;
    }
    .trig-sec { font-size: 0.66rem; color: #64748b; }
    .trig-action-pill {
      display: inline-block;
      width: fit-content;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.67rem;
      font-weight: 800;
      letter-spacing: 0.03em;
    }
    .pill-buy-conf { background: var(--tone-success-bg, rgba(16, 185, 129, 0.22)); color: var(--tone-success-fg, #34d399); border: 1px solid var(--tone-success-border, rgba(16, 185, 129, 0.45)); }
    .pill-mod-conf { background: var(--tone-info-bg, rgba(56, 189, 248, 0.18)); color: var(--tone-info-fg, #7dd3fc); border: 1px solid var(--tone-info-border, rgba(56, 189, 248, 0.4)); }
    .pill-intraday { background: var(--tone-warning-bg, rgba(245, 158, 11, 0.18)); color: var(--tone-warning-fg, #fbbf24); border: 1px solid var(--tone-warning-border, rgba(245, 158, 11, 0.4)); }
    .pill-caution { background: var(--tone-danger-bg, rgba(239, 68, 68, 0.16)); color: var(--tone-danger-fg, #f87171); border: 1px solid var(--tone-danger-border, rgba(239, 68, 68, 0.4)); }
    .trig-sub-mode { font-size: 0.66rem; color: #94a3b8; }
    .trig-arrow { color: #64748b; margin: 0 4px; }
    .trig-crossed-pct { font-size: 0.67rem; color: #34d399; }
    .trig-pat-name { font-weight: 700; color: #e2e8f0; }
    .score-pill.ft-low {
      background: var(--tone-danger-bg, rgba(239, 68, 68, 0.16));
      color: var(--tone-danger-fg, #f87171);
      border-color: var(--tone-danger-border, rgba(239, 68, 68, 0.35));
    }

    :host-context([data-theme='light']) .trig-pat-name { color: #0f172a; }
    :host-context([data-theme='light']) .trig-crossed-pct { color: #047857; }
    :host-context([data-theme='light']) .trig-sub-mode { color: #475569; }
    :host-context([data-theme='light']) .trig-loading,
    :host-context([data-theme='light']) .trig-empty { color: #475569; }
  `]
})
export class TriggerAlertsBannerComponent implements OnInit, OnDestroy {
  @ViewChild('idxTpl', { static: true }) idxTpl!: TemplateRef<any>;
  @ViewChild('symTpl', { static: true }) symTpl!: TemplateRef<any>;
  @ViewChild('statusTpl', { static: true }) statusTpl!: TemplateRef<any>;
  @ViewChild('trigTpl', { static: true }) trigTpl!: TemplateRef<any>;
  @ViewChild('tgtTpl', { static: true }) tgtTpl!: TemplateRef<any>;
  @ViewChild('slTpl', { static: true }) slTpl!: TemplateRef<any>;
  @ViewChild('ftTpl', { static: true }) ftTpl!: TemplateRef<any>;
  @ViewChild('patTpl', { static: true }) patTpl!: TemplateRef<any>;

  data = signal<TriggerCrossResponse | null>(null);
  loading = signal<boolean>(false);
  collapsed = signal<boolean>(false);
  scope = signal<'universe' | 'monitored'>('monitored');
  filter = signal<TriggerFilter>('ALL');
  sectorFilter = signal<string>('ALL');
  emaAlignedOnly = signal<boolean>(false);
  searchQuery = signal<string>('');

  columns!: StoxGridColumn<TriggerCrossAlert>[];
  readonly rowSymbolFn = (a: TriggerCrossAlert) => a.symbol;

  private pollHandle: any = null;
  private loadSeq = 0;

  allAlerts = computed(() => {
    const alerts = this.data()?.alerts || [];
    if (this.scope() === 'universe') {
      const activeSyms = new Set(stocksStore.filteredStocks().map(s => s.symbol.toUpperCase()));
      return alerts.filter(a => activeSyms.has(a.symbol.toUpperCase()));
    }
    return alerts;
  });
  confirmedCount = computed(() => this.allAlerts().filter(a => a.status === 'CONFIRMED_DAILY_CLOSE').length);
  intradayCount = computed(() => this.allAlerts().filter(a => a.status === 'INTRADAY_TRIGGER_CROSSED').length);
  highQualityCount = computed(() => this.allAlerts().filter(a => a.follow_through_score >= 75).length);

  availableSectors = computed<string[]>(() => {
    const set = new Set<string>();
    for (const a of this.allAlerts()) {
      if (a.sector) set.add(a.sector);
    }
    return Array.from(set).sort();
  });

  filteredAlerts = computed(() => {
    const f = this.filter();
    const sf = this.sectorFilter();
    const emaOnly = this.emaAlignedOnly();
    const q = this.searchQuery().trim().toLowerCase();
    let list = this.allAlerts();
    if (f === 'CONFIRMED_DAILY_CLOSE') list = list.filter(a => a.status === 'CONFIRMED_DAILY_CLOSE');
    else if (f === 'INTRADAY_TRIGGER_CROSSED') list = list.filter(a => a.status === 'INTRADAY_TRIGGER_CROSSED');
    else if (f === 'HIGH_FT') list = list.filter(a => a.follow_through_score >= 75);
    if (emaOnly) list = list.filter(a => a.ema_aligned);
    if (sf !== 'ALL') list = list.filter(a => a.sector === sf);
    if (q) {
      list = list.filter(a =>
        a.symbol.toLowerCase().includes(q) ||
        (a.name || '').toLowerCase().includes(q) ||
        (a.pattern_name || '').toLowerCase().includes(q)
      );
    }
    return list;
  });

  onSectorChange(e: Event): void {
    this.sectorFilter.set((e.target as HTMLSelectElement).value);
  }

  onSearchInput(e: Event): void {
    this.searchQuery.set((e.target as HTMLInputElement).value);
  }

  constructor() {
    effect(() => {
      // Reload when active universe changes in universe mode
      stocksStore.activeUniverse();
      if (this.scope() === 'universe') {
        this.load();
      }
    });
  }

  ngOnInit(): void {
    this.columns = [
      { id: 'idx', header: '#', cellTemplate: this.idxTpl, align: 'right', cellClass: 'col-num' },
      { id: 'symbol', header: 'Stock', accessorFn: a => a.symbol, cellTemplate: this.symTpl, sortable: true },
      { id: 'status', header: 'Action / Status', accessorFn: a => a.action_flag, cellTemplate: this.statusTpl, sortable: true },
      { id: 'trigger', header: 'Trigger → Price', accessorFn: a => a.crossed_by_pct, cellTemplate: this.trigTpl, sortable: true },
      { id: 'target', header: 'Target & Profit', accessorFn: a => a.profit_potential_pct, cellTemplate: this.tgtTpl, sortable: true },
      { id: 'stop', header: 'Stop & R:R', accessorFn: a => a.rr_ratio, cellTemplate: this.slTpl, sortable: true },
      { id: 'follow', header: 'Next-Day Follow-Through', accessorFn: a => a.follow_through_score, cellTemplate: this.ftTpl, sortable: true },
      { id: 'pattern', header: 'Pattern & Signals', accessorFn: a => a.pattern_name, cellTemplate: this.patTpl, sortable: true, cellClass: 'col-pattern' },
    ];
    this.load();
    wsService.on('trigger_alert', this.onWsTrigger);
    wsService.on('quotes_updated', this.onWsTrigger);
    wsService.on('analysis_done', this.onWsTrigger);
    // Fallback poll ONLY when WebSocket is disconnected and tab is visible
    this.pollHandle = setInterval(() => {
      if (wsService.isConnected()) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      this.load(true);
    }, 120_000);
  }

  private onWsTrigger = () => {
    if (typeof document === 'undefined' || !document.hidden) this.load(true);
  };

  ngOnDestroy(): void {
    if (this.pollHandle) {
      clearInterval(this.pollHandle);
      this.pollHandle = null;
    }
    wsService.off('trigger_alert', this.onWsTrigger);
    wsService.off('quotes_updated', this.onWsTrigger);
    wsService.off('analysis_done', this.onWsTrigger);
  }

  setScope(mode: 'universe' | 'monitored'): void {
    if (this.scope() === mode) return;
    this.scope.set(mode);
  }

  actionPillClass(a: TriggerCrossAlert): string {
    if (a.action_flag.includes('BUY CONFIRMED')) return 'pill-buy-conf';
    if (a.action_flag.includes('CONFIRMED')) return 'pill-mod-conf';
    if (a.action_flag.includes('INTRADAY')) return 'pill-intraday';
    return 'pill-caution';
  }

  openDetail(a: TriggerCrossAlert): void {
    if (a?.symbol) {
      stocksStore.selectSymbol(a.symbol);
    }
  }

  async load(silent: boolean = false): Promise<void> {
    const seq = ++this.loadSeq;
    if (!silent) this.loading.set(true);
    try {
      const res = await ApiService.getTriggeredBreakouts('monitored');
      if (seq === this.loadSeq) {
        this.data.set(res);
      }
    } catch {
      // Keep previous snapshot on transient poll errors
    } finally {
      if (seq === this.loadSeq) {
        this.loading.set(false);
      }
    }
  }
}
