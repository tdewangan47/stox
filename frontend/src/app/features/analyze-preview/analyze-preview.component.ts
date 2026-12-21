import { Component, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../../core/services/api.service';
import { stocksStore } from '../../core/stores/stocks.store';

export interface SymbolSuggestion {
  symbol: string;
  name?: string;
  sector?: string;
}

export interface PreviewEntry {
  symbol: string;
  inCatalog: boolean;
  stock: any;
  analyzedAt: string;
  savedAt: number;
}

const QUICK_ANALYZE_STORAGE_KEY = 'stox_quick_analyze_history_v1';
const QUICK_ANALYZE_TTL_MS = 30 * 24 * 60 * 60 * 1000; // 30 days (1 month)
const QUICK_ANALYZE_MAX_ITEMS = 50;

@Component({
  selector: 'app-analyze-preview',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="preview-page">
      <div class="stox-banner-wrap">
        <div class="stox-banner-card">
          <div class="stox-banner-header">
            <div class="stox-banner-title-block">
              <h2 class="stox-banner-heading">🔬 Quick Analyze (Sandbox Preview)</h2>
              <p class="stox-banner-sub">
                Run the full deterministic + ML multi-agent analysis on any NSE stock <strong>without adding it to your catalog</strong>. Review the verdict, ML win probability, trade plan, and drivers first — then add to catalog only if it earns a spot.
              </p>
            </div>
            <div class="stox-banner-controls">
              <span class="preview-badge">Catalog-Free Mode</span>
            </div>
          </div>
        </div>
      </div>

      <!-- Search & Analyze Bar -->
      <div class="search-card">
        <div class="search-row">
          <div class="search-input-wrap">
            <input
              type="text"
              class="search-input"
              placeholder="Enter NSE symbol or company name (e.g. TATASTEEL, RELIANCE, INFY)..."
              [ngModel]="query()"
              (ngModelChange)="onQueryChange($event)"
              (keyup.enter)="runPreview()"
              [disabled]="analyzing()"
            />
            @if (suggestions().length > 0 && showSuggestions()) {
              <div class="suggestions-dropdown">
                @for (item of suggestions(); track item.symbol) {
                  <button
                    type="button"
                    class="suggestion-item"
                    (click)="selectSuggestion(item)"
                  >
                    <span class="sug-sym">{{ item.symbol }}</span>
                    <span class="sug-name">{{ item.name }}</span>
                    @if (item.sector) {
                      <span class="sug-sec">{{ item.sector }}</span>
                    }
                  </button>
                }
              </div>
            }
          </div>

          <button
            type="button"
            class="analyze-btn"
            (click)="runPreview()"
            [disabled]="analyzing() || !query().trim()"
          >
            @if (analyzing()) {
              <span class="spinner"></span> Analyzing...
            } @else {
              <span>🔬</span> Analyze Without Adding
            }
          </button>
        </div>

        @if (error()) {
          <div class="error-banner">⚠️ {{ error() }}</div>
        }
        @if (successMsg()) {
          <div class="success-banner">✅ {{ successMsg() }}</div>
        }
      </div>

      <!-- Active Preview Result -->
      @if (activeEntry(); as entry) {
        <div class="result-card">
          <div class="result-header">
            <div class="result-title-group">
              <span class="sym-pill">{{ entry.symbol }}</span>
              <div>
                <h3 class="company-name">{{ entry.stock.name || entry.symbol }}</h3>
                <div class="meta-line">
                  <span>{{ entry.stock.sector || 'NSE Equity' }}</span>
                  @if (entry.stock.price) {
                    <span>• ₹{{ entry.stock.price | number:'1.2-2' }}</span>
                  }
                  <span>• Analyzed {{ entry.analyzedAt }}</span>
                </div>
              </div>
            </div>

            <div class="result-actions">
              @if (entry.inCatalog) {
                <span class="in-catalog-badge">✓ In Catalog</span>
              } @else {
                <button
                  type="button"
                  class="add-catalog-btn"
                  (click)="addToCatalog(entry)"
                  [disabled]="addingSymbol() === entry.symbol"
                >
                  @if (addingSymbol() === entry.symbol) {
                    Adding...
                  } @else {
                    + Add to Catalog
                  }
                </button>
              }
            </div>
          </div>

          <!-- Core Quantitative Metrics -->
          <div class="metrics-grid">
            <div class="metric-box">
              <div class="metric-label">Verdict</div>
              <div class="metric-val">
                <span class="verdict-badge" [class.buy]="isBuy(entry.stock)" [class.sell]="isSell(entry.stock)">
                  {{ entry.stock.verdict || entry.stock.structured_signal?.verdict || 'HOLD' }}
                </span>
              </div>
            </div>

            <div class="metric-box">
              <div class="metric-label">Composite Score</div>
              <div class="metric-val">
                <span class="score-pill" [class.high-score]="(entry.stock.score || 0) >= 70">
                  {{ entry.stock.score != null ? (entry.stock.score | number:'1.0-1') : '—' }}
                </span>
              </div>
            </div>

            <div class="metric-box">
              <div class="metric-label">ML Win Prob</div>
              <div class="metric-val">
                @if (getMlProb(entry.stock) !== null) {
                  <span class="score-pill high-score">🤖 {{ getMlProb(entry.stock) | number:'1.0-1' }}%</span>
                } @else {
                  <span class="muted">—</span>
                }
              </div>
            </div>

            <div class="metric-box">
              <div class="metric-label">Entry / Trigger</div>
              <div class="metric-val">
                @if (entry.stock.entry_price || entry.stock.structured_signal?.entry_price) {
                  <span class="entry-chip">₹{{ (entry.stock.entry_price || entry.stock.structured_signal?.entry_price) | number:'1.2-2' }}</span>
                } @else {
                  <span class="muted">—</span>
                }
              </div>
            </div>

            <div class="metric-box">
              <div class="metric-label">Stop Loss</div>
              <div class="metric-val">
                @if (entry.stock.stop_loss || entry.stock.structured_signal?.stop_loss) {
                  <span class="sl-chip">₹{{ (entry.stock.stop_loss || entry.stock.structured_signal?.stop_loss) | number:'1.2-2' }}</span>
                } @else {
                  <span class="muted">—</span>
                }
              </div>
            </div>

            <div class="metric-box">
              <div class="metric-label">Target</div>
              <div class="metric-val">
                @if (entry.stock.target_price || entry.stock.structured_signal?.target_price) {
                  <span class="upside-pill">₹{{ (entry.stock.target_price || entry.stock.structured_signal?.target_price) | number:'1.2-2' }}</span>
                } @else {
                  <span class="muted">—</span>
                }
              </div>
            </div>
          </div>

          <!-- ML Drivers -->
          @if (getMlDrivers(entry.stock).length > 0) {
            <div class="detail-section">
              <div class="section-label">🤖 Top ML Signal Drivers</div>
              <div class="micro-tags">
                @for (drv of getMlDrivers(entry.stock); track $index) {
                  <span class="micro-tag" [class.micro-tag--good]="drv.direction === 'bullish' || (drv.impact || 0) > 0">
                    {{ drv.label || drv.feature || drv }}
                  </span>
                }
              </div>
            </div>
          }

          <!-- Summary / Rationale -->
          @if (entry.stock.summary || entry.stock.structured_signal?.rationale) {
            <div class="detail-section">
              <div class="section-label">📝 Synthesis Summary</div>
              <p class="summary-text">{{ entry.stock.summary || entry.stock.structured_signal?.rationale }}</p>
            </div>
          }
        </div>
      }

      <!-- 30-Day Saved Preview History -->
      @if (history().length > 0) {
        <div class="history-card">
          <div class="history-header">
            <h4>Saved Quick Previews ({{ history().length }})</h4>
            <span class="history-hint">Saved locally for 30 days · Click "+ Add to Catalog" to track permanently</span>
          </div>
          <div class="history-list">
            @for (item of history(); track item.symbol) {
              <div
                class="history-item"
                [class.active]="activeEntry()?.symbol === item.symbol"
                (click)="activeEntry.set(item)"
              >
                <span class="sym-pill">{{ item.symbol }}</span>
                <span class="hist-name">{{ item.stock.name || item.symbol }}</span>
                <span class="verdict-badge">{{ item.stock.verdict || item.stock.structured_signal?.verdict || 'HOLD' }}</span>
                @if (item.inCatalog) {
                  <span class="hist-tag">In Catalog</span>
                } @else {
                  <span class="hist-tag preview-only">Preview Only</span>
                }
              </div>
            }
          </div>
        </div>
      }
    </div>
  `,
  styles: [`
    .preview-page { padding: 16px 20px; max-width: 1120px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
    .preview-badge { font-size: 11px; font-weight: 600; padding: 4px 10px; border-radius: 999px; background: rgba(56, 189, 248, 0.14); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.3); }
    .search-card, .result-card, .history-card {
      background: var(--bg-card, #0f172a);
      border: 1px solid var(--border-color, #1e293b);
      border-radius: 12px;
      padding: 16px;
    }
    .search-row { display: flex; gap: 10px; align-items: stretch; }
    .search-input-wrap { position: relative; flex: 1; }
    .search-input {
      width: 100%; padding: 10px 14px; border-radius: 8px;
      border: 1px solid var(--border-color, #334155);
      background: var(--bg-input, #020617); color: var(--text-primary, #f1f5f9);
      font-size: 14px; outline: none; box-sizing: border-box;
    }
    .search-input:focus { border-color: #38bdf8; }
    .suggestions-dropdown {
      position: absolute; top: calc(100% + 4px); left: 0; right: 0; z-index: 40;
      background: var(--bg-card, #0f172a); border: 1px solid var(--border-color, #334155);
      border-radius: 8px; max-height: 260px; overflow-y: auto; box-shadow: 0 12px 24px rgba(0,0,0,0.35);
    }
    .suggestion-item {
      width: 100%; text-align: left; padding: 8px 12px; border: none; background: transparent;
      color: var(--text-primary, #e2e8f0); cursor: pointer; display: flex; gap: 10px; align-items: center; font-size: 13px;
    }
    .suggestion-item:hover { background: rgba(56, 189, 248, 0.1); }
    .sug-sym { font-weight: 700; color: #38bdf8; min-width: 100px; }
    .sug-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .sug-sec { font-size: 11px; color: #94a3b8; }
    .analyze-btn {
      padding: 10px 18px; border-radius: 8px; border: none; cursor: pointer;
      background: linear-gradient(135deg, #0284c7, #2563eb); color: #fff;
      font-weight: 600; font-size: 13px; display: inline-flex; align-items: center; gap: 6px; white-space: nowrap;
    }
    .analyze-btn:disabled { opacity: 0.55; cursor: not-allowed; }
    .error-banner { margin-top: 10px; padding: 8px 12px; border-radius: 8px; background: rgba(239,68,68,0.12); color: #f87171; font-size: 13px; }
    .success-banner { margin-top: 10px; padding: 8px 12px; border-radius: 8px; background: rgba(34,197,94,0.12); color: #4ade80; font-size: 13px; }
    .result-header { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; padding-bottom: 14px; border-bottom: 1px solid var(--border-color, #1e293b); }
    .result-title-group { display: flex; align-items: center; gap: 12px; }
    .company-name { margin: 0; font-size: 17px; font-weight: 700; color: var(--text-primary, #f8fafc); }
    .meta-line { font-size: 12px; color: #94a3b8; display: flex; gap: 8px; margin-top: 2px; }
    .add-catalog-btn {
      padding: 8px 16px; border-radius: 8px; border: 1px solid rgba(34,197,94,0.4);
      background: rgba(34,197,94,0.15); color: #4ade80; font-weight: 600; font-size: 13px; cursor: pointer;
    }
    .add-catalog-btn:hover:not(:disabled) { background: rgba(34,197,94,0.25); }
    .in-catalog-badge { font-size: 12px; font-weight: 600; padding: 6px 12px; border-radius: 8px; background: rgba(148,163,184,0.15); color: #94a3b8; }
    .metrics-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-top: 14px; }
    .metric-box { background: rgba(15,23,42,0.5); border: 1px solid var(--border-color, #1e293b); border-radius: 8px; padding: 10px 12px; }
    .metric-label { font-size: 11px; color: #94a3b8; margin-bottom: 6px; text-transform: uppercase; letter-spacing: 0.04em; }
    .metric-val { font-size: 14px; font-weight: 600; }
    .detail-section { margin-top: 14px; }
    .section-label { font-size: 12px; font-weight: 600; color: #94a3b8; margin-bottom: 6px; }
    .summary-text { margin: 0; font-size: 13px; line-height: 1.55; color: var(--text-primary, #cbd5e1); white-space: pre-line; }
    .history-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
    .history-header h4 { margin: 0; font-size: 14px; color: var(--text-primary, #e2e8f0); }
    .history-hint { font-size: 11px; color: #94a3b8; }
    .history-list { display: flex; flex-direction: column; gap: 6px; }
    .history-item {
      display: flex; align-items: center; gap: 10px; padding: 8px 10px; border-radius: 8px;
      border: 1px solid transparent; cursor: pointer; background: rgba(15,23,42,0.4);
    }
    .history-item:hover, .history-item.active { border-color: rgba(56,189,248,0.4); background: rgba(56,189,248,0.08); }
    .hist-name { flex: 1; font-size: 13px; color: var(--text-primary, #e2e8f0); }
    .hist-tag { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: rgba(148,163,184,0.15); color: #94a3b8; }
    .hist-tag.preview-only { background: rgba(56,189,248,0.12); color: #38bdf8; }
    .muted { color: #64748b; }
    .spinner { width: 12px; height: 12px; border: 2px solid rgba(255,255,255,0.3); border-top-color: #fff; border-radius: 50%; animation: spin 0.7s linear infinite; display: inline-block; }
    @keyframes spin { to { transform: rotate(360deg); } }
  `]
})
export class AnalyzePreviewComponent {
  query = signal('');
  selectedMeta = signal<{ name: string; sector: string } | null>(null);
  suggestions = signal<SymbolSuggestion[]>([]);
  showSuggestions = signal(false);
  analyzing = signal(false);
  addingSymbol = signal<string | null>(null);
  error = signal<string | null>(null);
  successMsg = signal<string | null>(null);
  activeEntry = signal<PreviewEntry | null>(null);
  history = signal<PreviewEntry[]>([]);

  private searchTimer: any = null;

  constructor() {
    const saved = this.loadSavedHistory();
    if (saved.length > 0) {
      this.history.set(saved);
    }
  }

  private loadSavedHistory(): PreviewEntry[] {
    try {
      const raw = localStorage.getItem(QUICK_ANALYZE_STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      const cutoff = Date.now() - QUICK_ANALYZE_TTL_MS;
      const valid = parsed
        .filter((e: any) => e && typeof e.symbol === 'string' && e.stock && typeof e.savedAt === 'number' && e.savedAt >= cutoff)
        .slice(0, QUICK_ANALYZE_MAX_ITEMS) as PreviewEntry[];
      if (valid.length !== parsed.length) {
        this.persistHistory(valid);
      }
      return valid;
    } catch {
      return [];
    }
  }

  private persistHistory(entries: PreviewEntry[]): void {
    try {
      const cutoff = Date.now() - QUICK_ANALYZE_TTL_MS;
      const pruned = entries.filter(e => e.savedAt >= cutoff).slice(0, QUICK_ANALYZE_MAX_ITEMS);
      localStorage.setItem(QUICK_ANALYZE_STORAGE_KEY, JSON.stringify(pruned));
    } catch {
      // Ignore storage quota / private mode errors
    }
  }

  onQueryChange(val: string): void {
    this.query.set(val);
    this.selectedMeta.set(null);
    this.error.set(null);
    const trimmed = val.trim();
    if (this.searchTimer) clearTimeout(this.searchTimer);
    if (trimmed.length < 2) {
      this.suggestions.set([]);
      this.showSuggestions.set(false);
      return;
    }
    this.searchTimer = setTimeout(async () => {
      try {
        const res = await ApiService.searchSymbol(trimmed);
        this.suggestions.set((res || []).slice(0, 8));
        this.showSuggestions.set(true);
      } catch {
        this.suggestions.set([]);
      }
    }, 250);
  }

  selectSuggestion(item: SymbolSuggestion): void {
    this.query.set(item.symbol);
    this.selectedMeta.set({ name: item.name || '', sector: item.sector || '' });
    this.showSuggestions.set(false);
  }

  async runPreview(): Promise<void> {
    const raw = this.query().trim().toUpperCase();
    if (!raw || this.analyzing()) return;

    this.showSuggestions.set(false);
    this.analyzing.set(true);
    this.error.set(null);
    this.successMsg.set(null);

    const meta = this.selectedMeta();
    try {
      const resp = await ApiService.analyzePreview(raw, meta?.name || '', meta?.sector || '');
      if (resp && resp.status === 'ok' && resp.stock) {
        const now = Date.now();
        const entry: PreviewEntry = {
          symbol: resp.symbol || raw,
          inCatalog: Boolean(resp.in_catalog),
          stock: resp.stock,
          analyzedAt: new Date(now).toLocaleString(),
          savedAt: now,
        };
        this.activeEntry.set(entry);
        const prev = this.history().filter(h => h.symbol !== entry.symbol);
        const next = [entry, ...prev].slice(0, QUICK_ANALYZE_MAX_ITEMS);
        this.history.set(next);
        this.persistHistory(next);
      } else {
        this.error.set(resp?.message || `Failed to analyze ${raw}.`);
      }
    } catch (err: any) {
      this.error.set(err?.message || `Failed to analyze ${raw}.`);
    } finally {
      this.analyzing.set(false);
    }
  }

  async addToCatalog(entry: PreviewEntry): Promise<void> {
    if (entry.inCatalog || this.addingSymbol()) return;
    this.addingSymbol.set(entry.symbol);
    this.error.set(null);
    this.successMsg.set(null);
    try {
      const name = entry.stock?.name || entry.symbol;
      const sector = entry.stock?.sector || 'NSE';
      await ApiService.addSymbol(entry.symbol, name, sector, 'NSE');
      const updated: PreviewEntry = { ...entry, inCatalog: true };
      this.activeEntry.set(updated);
      const next = this.history().map(h => (h.symbol === entry.symbol ? updated : h));
      this.history.set(next);
      this.persistHistory(next);
      this.successMsg.set(`${entry.symbol} added to your Catalog.`);
      stocksStore.loadUniverse(stocksStore.activeUniverse());
    } catch (err: any) {
      this.error.set(err?.message || `Could not add ${entry.symbol} to catalog.`);
    } finally {
      this.addingSymbol.set(null);
    }
  }

  getMlProb(stock: any): number | null {
    const val = stock?.ml_win_prob ?? stock?.structured_signal?.ml_win_prob;
    return typeof val === 'number' && !Number.isNaN(val) ? val : null;
  }

  getMlDrivers(stock: any): any[] {
    const drv = stock?.ml_drivers ?? stock?.structured_signal?.ml_drivers;
    return Array.isArray(drv) ? drv : [];
  }

  isBuy(stock: any): boolean {
    const v = String(stock?.verdict || stock?.structured_signal?.verdict || '').toUpperCase();
    return v.includes('BUY') || v.includes('ACCUMULATE');
  }

  isSell(stock: any): boolean {
    const v = String(stock?.verdict || stock?.structured_signal?.verdict || '').toUpperCase();
    return v.includes('SELL') || v.includes('AVOID');
  }
}
