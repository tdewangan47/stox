import { Component, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';

export interface JournalTrade {
  id: number;
  symbol: string;
  direction: string;
  entry_price: number;
  stop_loss: number;
  target_price: number | null;
  quantity: number;
  status: 'OPEN' | 'CLOSED';
  exit_price: number | null;
  cost_pct: number;
  gross_pnl_rs: number | null;
  net_pnl_rs: number | null;
  r_multiple: number | null;
  strategy: string;
  notes: string;
  created_at: string;
  closed_at: string | null;
}

export interface JournalSummary {
  total_trades: number;
  open_count: number;
  closed_count: number;
  win_rate_pct: number;
  avg_r_multiple: number;
  profit_factor: number;
  total_net_pnl_rs: number;
}

@Component({
  selector: 'app-trade-journal',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="journal-wrap">
      <div class="journal-header">
        <div>
          <h2>📓 Trade Journal &amp; Paper-Trading Ledger</h2>
          <p class="sub">Strictly local read-only ledger with Indian NSE round-trip cost &amp; R-multiple tracking.</p>
        </div>
        <button type="button" class="btn-refresh" (click)="loadJournal()">↻ Refresh</button>
      </div>

      <div class="kpi-row" *ngIf="summary() as s">
        <div class="kpi-card">
          <div class="kpi-lbl">Total / Open</div>
          <div class="kpi-val">{{ s.total_trades }} <span class="muted">({{ s.open_count }} open)</span></div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">Win Rate</div>
          <div class="kpi-val">{{ s.win_rate_pct }}%</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">Avg R-Multiple</div>
          <div class="kpi-val" [class.pos]="s.avg_r_multiple > 0" [class.neg]="s.avg_r_multiple < 0">{{ s.avg_r_multiple }}R</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">Profit Factor</div>
          <div class="kpi-val">{{ s.profit_factor }}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">Net Realized P&amp;L</div>
          <div class="kpi-val" [class.pos]="s.total_net_pnl_rs > 0" [class.neg]="s.total_net_pnl_rs < 0">
            ₹{{ s.total_net_pnl_rs | number:'1.2-2' }}
          </div>
        </div>
      </div>

      <form class="trade-form" (ngSubmit)="openTrade()">
        <input type="text" [(ngModel)]="form.symbol" name="symbol" placeholder="Symbol (e.g. RELIANCE)" required />
        <input type="number" step="0.05" [(ngModel)]="form.entry_price" name="entry_price" placeholder="Entry ₹" required />
        <input type="number" step="0.05" [(ngModel)]="form.stop_loss" name="stop_loss" placeholder="Stop Loss ₹" required />
        <input type="number" step="0.05" [(ngModel)]="form.target_price" name="target_price" placeholder="Target ₹" />
        <input type="number" [(ngModel)]="form.quantity" name="quantity" placeholder="Qty" required />
        <input type="text" [(ngModel)]="form.strategy" name="strategy" placeholder="Strategy (5D / BTST / Swing)" />
        <button type="submit" class="btn-primary" [disabled]="saving()">+ Log Trade</button>
      </form>

      <div class="error-msg" *ngIf="error()">{{ error() }}</div>

      <div class="table-wrap">
        <table class="journal-table">
          <thead>
            <tr>
              <th>Symbol</th>
              <th>Status</th>
              <th>Entry</th>
              <th>Stop</th>
              <th>Target</th>
              <th>Qty</th>
              <th>Exit</th>
              <th>Net P&amp;L (₹)</th>
              <th>R-Mult</th>
              <th>Strategy</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            <tr *ngFor="let t of trades()">
              <td><strong>{{ t.symbol }}</strong></td>
              <td><span class="pill" [class.pill-open]="t.status === 'OPEN'" [class.pill-closed]="t.status === 'CLOSED'">{{ t.status }}</span></td>
              <td>₹{{ t.entry_price | number:'1.2-2' }}</td>
              <td>₹{{ t.stop_loss | number:'1.2-2' }}</td>
              <td>{{ t.target_price ? ('₹' + (t.target_price | number:'1.2-2')) : '—' }}</td>
              <td>{{ t.quantity }}</td>
              <td>{{ t.exit_price ? ('₹' + (t.exit_price | number:'1.2-2')) : '—' }}</td>
              <td [class.pos]="(t.net_pnl_rs ?? 0) > 0" [class.neg]="(t.net_pnl_rs ?? 0) < 0">
                {{ t.net_pnl_rs !== null ? ('₹' + (t.net_pnl_rs | number:'1.2-2')) : '—' }}
              </td>
              <td>{{ t.r_multiple !== null ? (t.r_multiple + 'R') : '—' }}</td>
              <td>{{ t.strategy || '—' }}</td>
              <td>
                <ng-container *ngIf="t.status === 'OPEN'">
                  <input
                    type="number"
                    step="0.05"
                    class="exit-input"
                    [(ngModel)]="exitPrices[t.id]"
                    [name]="'exit_' + t.id"
                    placeholder="Exit ₹"
                  />
                  <button type="button" class="btn-close-trade" (click)="closeTrade(t.id)">Close</button>
                </ng-container>
                <span *ngIf="t.status === 'CLOSED'" class="muted">Closed</span>
              </td>
            </tr>
            <tr *ngIf="trades().length === 0">
              <td colspan="11" class="empty-cell">No trades logged yet. Use the form above to log a paper or real trade.</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  `,
  styles: [`
    .journal-wrap { padding: 20px; max-width: 1400px; margin: 0 auto; color: var(--text-primary, #e2e8f0); }
    .journal-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
    .journal-header h2 { margin: 0; font-size: 1.25rem; }
    .sub { margin: 4px 0 0; font-size: 0.85rem; color: var(--text-muted, #94a3b8); }
    .kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin-bottom: 16px; }
    .kpi-card { background: var(--card-bg, #111827); border: 1px solid var(--border-color, #1f2937); border-radius: 10px; padding: 12px 14px; }
    .kpi-lbl { font-size: 0.75rem; color: var(--text-muted, #94a3b8); text-transform: uppercase; letter-spacing: 0.04em; }
    .kpi-val { font-size: 1.25rem; font-weight: 700; margin-top: 4px; }
    .trade-form { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; background: var(--card-bg, #111827); padding: 12px; border-radius: 10px; border: 1px solid var(--border-color, #1f2937); }
    .trade-form input { background: var(--input-bg, #0b1220); color: inherit; border: 1px solid var(--border-color, #334155); border-radius: 6px; padding: 7px 10px; font-size: 0.85rem; min-width: 115px; }
    .btn-primary, .btn-refresh, .btn-close-trade { border: none; border-radius: 6px; padding: 7px 14px; font-weight: 600; cursor: pointer; font-size: 0.85rem; }
    .btn-primary { background: #10b981; color: #052e16; }
    .btn-refresh { background: #1e293b; color: #e2e8f0; }
    .btn-close-trade { background: #f59e0b; color: #1c1917; padding: 4px 10px; margin-left: 4px; }
    .exit-input { width: 82px; padding: 4px 6px; border-radius: 4px; border: 1px solid #334155; background: #0b1220; color: inherit; font-size: 0.8rem; }
    .table-wrap { overflow-x: auto; border: 1px solid var(--border-color, #1f2937); border-radius: 10px; }
    .journal-table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
    .journal-table th, .journal-table td { padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--border-color, #1f2937); }
    .journal-table th { background: rgba(15, 23, 42, 0.7); font-size: 0.75rem; text-transform: uppercase; color: #94a3b8; }
    .pill { padding: 2px 8px; border-radius: 999px; font-size: 0.72rem; font-weight: 700; }
    .pill-open { background: rgba(56, 189, 248, 0.15); color: #38bdf8; }
    .pill-closed { background: rgba(148, 163, 184, 0.15); color: #94a3b8; }
    .pos { color: #34d399; }
    .neg { color: #f87171; }
    .muted { color: #94a3b8; font-size: 0.8rem; }
    .empty-cell { text-align: center; padding: 24px; color: #94a3b8; }
    .error-msg { color: #f87171; margin-bottom: 10px; font-size: 0.85rem; }
  `],
})
export class TradeJournalComponent implements OnInit {
  trades = signal<JournalTrade[]>([]);
  summary = signal<JournalSummary | null>(null);
  saving = signal(false);
  error = signal<string | null>(null);
  exitPrices: Record<number, number | null> = {};

  form = {
    symbol: '',
    entry_price: null as number | null,
    stop_loss: null as number | null,
    target_price: null as number | null,
    quantity: 10 as number | null,
    strategy: 'SWING',
  };

  ngOnInit(): void {
    this.loadJournal();
  }

  async loadJournal(): Promise<void> {
    this.error.set(null);
    try {
      const resp = await fetch('/api/journal');
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      this.trades.set(data.trades || []);
      this.summary.set(data.summary || null);
    } catch (e: unknown) {
      this.error.set(e instanceof Error ? e.message : 'Failed to load journal');
    }
  }

  async openTrade(): Promise<void> {
    if (!this.form.symbol || !this.form.entry_price || !this.form.stop_loss || !this.form.quantity) {
      return;
    }
    this.saving.set(true);
    this.error.set(null);
    try {
      const resp = await fetch('/api/journal', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Stox-Request': '1' },
        body: JSON.stringify({
          symbol: this.form.symbol.toUpperCase().trim(),
          entry_price: Number(this.form.entry_price),
          stop_loss: Number(this.form.stop_loss),
          target_price: this.form.target_price ? Number(this.form.target_price) : null,
          quantity: Number(this.form.quantity),
          strategy: this.form.strategy || '',
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      this.form = { symbol: '', entry_price: null, stop_loss: null, target_price: null, quantity: 10, strategy: 'SWING' };
      await this.loadJournal();
    } catch (e: unknown) {
      this.error.set(e instanceof Error ? e.message : 'Failed to log trade');
    } finally {
      this.saving.set(false);
    }
  }

  async closeTrade(id: number): Promise<void> {
    const exitPrice = this.exitPrices[id];
    if (!exitPrice || exitPrice <= 0) {
      this.error.set('Enter a valid exit price before closing.');
      return;
    }
    this.error.set(null);
    try {
      const resp = await fetch('/api/journal/close', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Stox-Request': '1' },
        body: JSON.stringify({ id, exit_price: Number(exitPrice) }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      await this.loadJournal();
    } catch (e: unknown) {
      this.error.set(e instanceof Error ? e.message : 'Failed to close trade');
    }
  }
}
