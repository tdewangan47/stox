import { Component, OnInit, OnDestroy, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { wsService } from '../../core/services/ws.service';

interface LogFileItem {
  filename: string;
  size_kb: number;
  modified_at: string;
  url: string;
}

interface ModelVersionBucket {
  n?: number;
  green_rate_pct?: number;
  avg_return_pct?: number;
  profit_factor?: number;
}

interface MLMonitoring {
  model_available: boolean;
  trained_at: string | null;
  model_age_days: number | null;
  is_stale_model: boolean;
  expected_win_rate_pct: number | null;
  oos_profit_factor_65: number | null;
  live_v3_resolved: number;
  live_v3_win_rate_pct: number | null;
  drift_detected: boolean;
  warnings: string[];
}

interface BenchmarkAlpha {
  benchmark: string;
  n_compared: number;
  avg_benchmark_return_pct?: number;
  avg_alpha_pct?: number;
  median_alpha_pct?: number;
  outperformance_rate_pct?: number;
}

interface AccuracySummary {
  by_model_version?: Record<string, ModelVersionBucket>;
  benchmark_alpha?: BenchmarkAlpha;
  ml_monitoring?: MLMonitoring;
}

interface SystemStats {
  timestamp: string;
  latest_analysis_at: string | null;
  symbols: { catalog: number; curated: number; midcap250: number; all_nse: number };
  analysis: {
    total_analyzed: number;
    catalog_analyzed: number;
    catalog_pending: number;
    curated_analyzed: number;
    curated_pending: number;
    midcap250_analyzed: number;
    midcap250_pending: number;
    all_nse_analyzed: number;
    all_nse_pending: number;
  };
  queue: { engine?: string; pending?: number; in_progress?: number; completed?: number; failed?: number };
  storage: {
    symbols_parquet: string;
    candles_dir: string;
    candles_partitioned_count: number;
    cache_db: string;
    logs_dir: string;
  };
  logs: LogFileItem[];
}

@Component({
  selector: 'app-stats-page',
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="stats-page">
      <div class="stats-header">
        <div>
          <h2 class="stats-title">📊 System Statistics &amp; Daily Analysis Logs</h2>
          <p class="stats-sub">
            Live coverage across Parquet symbol universes, SQLite run queue, and per-day stock analysis logs.
          </p>
        </div>
        <button type="button" class="refresh-btn" (click)="refreshAll()" [disabled]="loading()">
          {{ loading() ? '⏳ Refreshing…' : '🔄 Refresh' }}
        </button>
      </div>

      @if (error()) {
        <div class="stats-error">⚠️ {{ error() }}</div>
      }

      @if (accuracy()?.ml_monitoring; as ml) {
        @if (ml.warnings.length > 0) {
          <div class="stats-error">
            @for (w of ml.warnings; track w) {
              <div>⚠️ {{ w }}</div>
            }
          </div>
        }
      }

      @if (stats(); as s) {
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">Total Symbols (Parquet)</div>
            <div class="kpi-value">{{ s.symbols.catalog }}</div>
            <div class="kpi-meta">Curated: {{ s.symbols.curated }} · Midcap: {{ s.symbols.midcap250 }} · Nifty 100: {{ s.symbols.all_nse }}</div>
          </div>
          <div class="kpi-card kpi-green">
            <div class="kpi-label">Analyzed Symbols</div>
            <div class="kpi-value">{{ s.analysis.catalog_analyzed }}</div>
            <div class="kpi-meta">Curated: {{ s.analysis.curated_analyzed }}/{{ s.symbols.curated }} · Last: {{ s.latest_analysis_at ? (s.latest_analysis_at | slice:0:19) : 'N/A' }}</div>
          </div>
          <div class="kpi-card kpi-amber">
            <div class="kpi-label">Run Queue Pending</div>
            <div class="kpi-value">{{ s.queue.pending ?? 0 }}</div>
            <div class="kpi-meta">In Progress: {{ s.queue.in_progress ?? 0 }} · Completed: {{ s.queue.completed ?? 0 }} · Failed: {{ s.queue.failed ?? 0 }}</div>
          </div>
          <div class="kpi-card kpi-sky">
            <div class="kpi-label">Unanalyzed (Catalog)</div>
            <div class="kpi-value">{{ s.analysis.catalog_pending }}</div>
            <div class="kpi-meta">Partitioned Candle Files: {{ s.storage.candles_partitioned_count }}</div>
          </div>
        </div>

        <div class="stats-two-col">
          <div class="panel">
            <h3 class="panel-title">🤖 ML Engine &amp; Model Version Accuracy</h3>
            @if (accuracy()?.ml_monitoring; as ml) {
              <div class="path-list" style="margin-bottom: 10px;">
                <div class="path-row">
                  <span>Model Status (v3.0.0)</span>
                  <code>{{ ml.model_available ? ('Active · ' + (ml.model_age_days ?? 0) + 'd old') : 'Not Trained' }}</code>
                </div>
                <div class="path-row">
                  <span>OOS Expected Win Rate (P ≥ 65%)</span>
                  <code>{{ ml.expected_win_rate_pct != null ? (ml.expected_win_rate_pct + '% (PF ' + (ml.oos_profit_factor_65 ?? '—') + ')') : 'N/A' }}</code>
                </div>
                <div class="path-row">
                  <span>Live v3.0.0 Realized Win Rate</span>
                  <code>{{ ml.live_v3_resolved > 0 && ml.live_v3_win_rate_pct != null ? (ml.live_v3_win_rate_pct + '% (n=' + ml.live_v3_resolved + ')') : 'Awaiting resolved calls' }}</code>
                </div>
                @if (accuracy()?.benchmark_alpha; as ba) {
                  <div class="path-row">
                    <span>Alpha vs Nifty 50 ({{ ba.benchmark }})</span>
                    <code>{{ ba.n_compared > 0 && ba.avg_alpha_pct != null ? ((ba.avg_alpha_pct >= 0 ? '+' : '') + ba.avg_alpha_pct + '% avg · Beat Nifty: ' + (ba.outperformance_rate_pct ?? 0) + '% (n=' + ba.n_compared + ')') : 'Awaiting resolved calls' }}</code>
                  </div>
                }
              </div>
            }
            @if (modelVersionRows().length > 0) {
              <div class="path-list">
                @for (mv of modelVersionRows(); track mv.version) {
                  <div class="path-row">
                    <span>Engine <strong>v{{ mv.version }}</strong> (n={{ mv.n }})</span>
                    <code>Green: {{ mv.greenRate }} · PF: {{ mv.pf }}</code>
                  </div>
                }
              </div>
            } @else {
              <div class="kpi-meta">No resolved predictions recorded yet across model versions.</div>
            }
          </div>

          <div class="panel">
            <h3 class="panel-title">⌨️ Quick Commands</h3>
            <div class="path-list">
              <div class="path-row"><span>Interactive Launcher</span><code>python stox.py</code></div>
              <div class="path-row"><span>Retrain ML Engine (v3.0)</span><code>python stox.py --retrain-ml</code></div>
              <div class="path-row"><span>Restart Backend (:8765)</span><code>python stox.py --restart-backend</code></div>
              <div class="path-row"><span>Start Backend &amp; UI</span><code>python stox.py --servers</code></div>
            </div>
          </div>
        </div>

        <div class="panel" style="margin-bottom: 16px;">
          <h3 class="panel-title">💾 Storage Paths</h3>
          <div class="path-list">
            <div class="path-row"><span>Symbols Table (Parquet)</span><code>{{ s.storage.symbols_parquet }}</code></div>
            <div class="path-row"><span>Candles (Parquet Dir)</span><code>{{ s.storage.candles_dir }}</code></div>
            <div class="path-row"><span>Cache DB (SQLite)</span><code>{{ s.storage.cache_db }}</code></div>
            <div class="path-row"><span>Daily Logs Dir</span><code>{{ s.storage.logs_dir }}</code></div>
          </div>
        </div>

        <div class="panel log-panel">
          <div class="log-header">
            <h3 class="panel-title">📄 Daily Analysis Log Viewer</h3>
            <div class="log-controls">
              @for (lf of s.logs; track lf.filename) {
                <button
                  type="button"
                  class="log-pill"
                  [class.active]="selectedLog() === lf.filename"
                  (click)="loadLog(lf.filename)">
                  {{ lf.filename }} ({{ lf.size_kb }} KB)
                </button>
              }
            </div>
          </div>
          @if (logMeta()) {
            <div class="log-meta">{{ logMeta() }}</div>
          }
          <pre class="log-viewer">{{ logContent() }}</pre>
        </div>
      }
    </div>
  `,
  styles: [`
    .stats-page { padding: 16px 20px 32px; max-width: 1440px; margin: 0 auto; color: var(--text-main, #e2e8f0); }
    .stats-header { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 16px; flex-wrap: wrap; }
    .stats-title { margin: 0; font-size: 1.25rem; font-weight: 700; color: var(--text-main, #e2e8f0); }
    .stats-sub { margin: 4px 0 0; font-size: 0.85rem; color: var(--text-muted, #8b9bb0); }
    .refresh-btn { background: var(--tone-info-bg, rgba(124, 185, 220, 0.09)); color: var(--tone-info-fg, #7cb9dc); border: 1px solid var(--tone-info-border, rgba(124, 185, 220, 0.20)); border-radius: 8px; padding: 7px 14px; font-weight: 600; cursor: pointer; }
    .refresh-btn:hover:not(:disabled) { opacity: 0.9; }
    .stats-error { padding: 10px 14px; border-radius: 8px; background: var(--tone-danger-bg, rgba(217, 138, 140, 0.09)); border: 1px solid var(--tone-danger-border, rgba(217, 138, 140, 0.20)); color: var(--tone-danger-fg, #d98a8c); margin-bottom: 14px; }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; margin-bottom: 16px; }
    .kpi-card { background: var(--bg-card, rgba(18, 26, 43, 0.75)); border: 1px solid var(--border-card, rgba(148, 163, 184, 0.16)); border-radius: 12px; padding: 14px 16px; }
    .kpi-green { border-left: 3px solid var(--tone-success-fg, #6ec4a7); }
    .kpi-amber { border-left: 3px solid var(--tone-warning-fg, #d9b574); }
    .kpi-sky { border-left: 3px solid var(--tone-info-fg, #7cb9dc); }
    .kpi-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--text-muted, #8b9bb0); }
    .kpi-value { font-size: 1.85rem; font-weight: 800; margin: 4px 0; color: var(--text-main, #e2e8f0); }
    .kpi-meta { font-size: 0.78rem; color: var(--text-muted, #8b9bb0); }
    .stats-two-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 12px; margin-bottom: 16px; }
    .panel { background: var(--bg-card, rgba(18, 26, 43, 0.75)); border: 1px solid var(--border-card, rgba(148, 163, 184, 0.16)); border-radius: 12px; padding: 14px 16px; }
    .panel-title { margin: 0 0 10px; font-size: 0.95rem; font-weight: 700; color: var(--text-main, #e2e8f0); }
    .path-list { display: flex; flex-direction: column; gap: 8px; }
    .path-row { display: flex; justify-content: space-between; align-items: center; gap: 10px; font-size: 0.82rem; flex-wrap: wrap; }
    .path-row span { color: var(--text-secondary, #b8c4d4); }
    .path-row code { background: var(--tone-info-bg, rgba(124, 185, 220, 0.09)); border: 1px solid var(--tone-info-border, rgba(124, 185, 220, 0.20)); padding: 3px 8px; border-radius: 6px; font-size: 0.78rem; color: var(--tone-info-fg, #7cb9dc); word-break: break-all; }
    .log-header { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
    .log-controls { display: flex; gap: 6px; flex-wrap: wrap; }
    .log-pill { background: var(--tone-neutral-bg, rgba(148, 163, 184, 0.08)); color: var(--tone-neutral-fg, #aeb8c6); border: 1px solid var(--tone-neutral-border, rgba(148, 163, 184, 0.16)); border-radius: 999px; padding: 4px 10px; font-size: 0.76rem; cursor: pointer; }
    .log-pill.active { background: var(--tone-info-bg, rgba(124, 185, 220, 0.09)); border-color: var(--tone-info-border, rgba(124, 185, 220, 0.20)); color: var(--tone-info-fg, #7cb9dc); font-weight: 600; }
    .log-meta { font-size: 0.76rem; color: var(--text-muted, #8b9bb0); margin-bottom: 6px; }
    .log-viewer { background: #0b1120; color: #cbd5e1; border: 1px solid var(--border-card, rgba(148, 163, 184, 0.18)); border-radius: 8px; padding: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.78rem; line-height: 1.45; max-height: 460px; overflow: auto; white-space: pre-wrap; margin: 0; }
    :host-context([data-theme='light']) .log-viewer { background: var(--bg-input, #f7f9fc); color: var(--text-main, #1e293b); border-color: var(--border-color, rgba(30, 41, 59, 0.13)); }
  `],
})
export class StatsComponent implements OnInit, OnDestroy {
  stats = signal<SystemStats | null>(null);
  loading = signal(false);
  error = signal<string | null>(null);
  selectedLog = signal<string | null>(null);
  logContent = signal<string>('Loading daily analysis log…');
  logMeta = signal<string>('');
  accuracy = signal<AccuracySummary | null>(null);
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private wsDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  private refreshInFlight = false;
  private onWsChange = () => {
    if (document.hidden || this.wsDebounceTimer) return;
    this.wsDebounceTimer = setTimeout(() => {
      this.wsDebounceTimer = null;
      if (!document.hidden && !this.refreshInFlight) void this.refreshAll(true);
    }, 5000);
  };

  modelVersionRows(): Array<{ version: string; n: number; greenRate: string; pf: string }> {
    const map = this.accuracy()?.by_model_version;
    if (!map) return [];
    return Object.entries(map).map(([version, b]) => ({
      version,
      n: Number(b?.n ?? 0),
      greenRate: b?.green_rate_pct != null ? `${b.green_rate_pct}%` : '—',
      pf: b?.profit_factor != null ? `${b.profit_factor}` : '—',
    }));
  }

  ngOnInit(): void {
    this.refreshAll();
    // Push-first: refresh stats only when backend emits analysis/cache changes over /ws
    wsService.on('analysis_done', this.onWsChange);
    wsService.on('cache_invalidated', this.onWsChange);
    // Fallback poll ONLY when WebSocket is disconnected and tab is visible
    this.pollTimer = setInterval(() => {
      if (wsService.isConnected()) return;
      if (!document.hidden && !this.refreshInFlight) void this.refreshAll(true);
    }, 120_000);
  }

  ngOnDestroy(): void {
    if (this.pollTimer) clearInterval(this.pollTimer);
    if (this.wsDebounceTimer) clearTimeout(this.wsDebounceTimer);
    wsService.off('analysis_done', this.onWsChange);
    wsService.off('cache_invalidated', this.onWsChange);
  }

  async refreshAll(silent = false): Promise<void> {
    if (this.refreshInFlight) return;
    this.refreshInFlight = true;
    if (!silent) this.loading.set(true);
    this.error.set(null);
    try {
      const [res, accRes] = await Promise.all([
        fetch('/api/stats'),
        fetch('/api/accuracy').catch(() => null),
      ]);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: SystemStats = await res.json();
      this.stats.set(data);
      if (accRes && accRes.ok) {
        const accData: AccuracySummary = await accRes.json();
        this.accuracy.set(accData);
      }
      const target = this.selectedLog() || (data.logs.length > 0 ? data.logs[0].filename : null);
      if (target) {
        await this.loadLog(target);
      } else {
        this.logContent.set('No daily analysis logs generated yet. Run python stox.py to create today’s log.');
        this.logMeta.set('');
      }
    } catch (e: unknown) {
      this.error.set(e instanceof Error ? e.message : 'Failed to load statistics');
    } finally {
      this.refreshInFlight = false;
      if (!silent) this.loading.set(false);
    }
  }

  async loadLog(filename: string): Promise<void> {
    this.selectedLog.set(filename);
    try {
      const res = await fetch(`/api/logs?file=${encodeURIComponent(filename)}&tail=400`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      this.logContent.set(data.content || '(empty log)');
      this.logMeta.set(`${data.filename} — showing last ${data.showing_lines ?? 0} of ${data.total_lines ?? 0} lines`);
    } catch (e: unknown) {
      this.logContent.set(`Failed to load ${filename}: ${e instanceof Error ? e.message : 'error'}`);
    }
  }
}
