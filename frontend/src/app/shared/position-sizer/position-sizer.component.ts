import { Component, Input, OnChanges, SimpleChanges, signal, computed } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient } from '@angular/common/http';

@Component({
  selector: 'app-position-sizer',
  standalone: true,
  imports: [CommonModule],
  template: `
    <div class="ps-card">
      <div class="ps-header">
        <span class="ps-title">📐 Position Sizer &amp; Trade Plan ({{ symbol }})</span>
        <span class="ps-badge">NSE CNC Cost: 0.38% RT</span>
      </div>

      <div class="ps-inputs">
        <label class="ps-field">
          <span>Account Capital (Rs.)</span>
          <input type="number" [value]="capital()" (input)="onNum($event, capital)" min="10000" step="25000" />
        </label>
        <label class="ps-field">
          <span>Risk / Trade (%)</span>
          <input type="number" [value]="riskPct()" (input)="onNum($event, riskPct)" min="0.25" max="5" step="0.25" />
        </label>
        <label class="ps-field">
          <span>Entry (Rs.)</span>
          <input type="number" [value]="entry()" (input)="onNum($event, entry)" min="0.05" step="0.5" />
        </label>
        <label class="ps-field">
          <span>Stop Loss (Rs.)</span>
          <input type="number" [value]="stopLoss()" (input)="onNum($event, stopLoss)" min="0.05" step="0.5" />
        </label>
        <label class="ps-field">
          <span>Target (Rs.)</span>
          <input type="number" [value]="target()" (input)="onNum($event, target)" min="0.05" step="0.5" />
        </label>
      </div>

      <div class="ps-metrics">
        <div class="ps-metric">
          <span class="ps-mlabel">Suggested Qty</span>
          <span class="ps-mval ps-accent">{{ calc().qty }} sh</span>
        </div>
        <div class="ps-metric">
          <span class="ps-mlabel">Capital Deployed</span>
          <span class="ps-mval">Rs. {{ calc().deployed | number:'1.0-0' }} ({{ calc().allocPct | number:'1.1-1' }}%)</span>
        </div>
        <div class="ps-metric">
          <span class="ps-mlabel">Max Risk (incl. costs)</span>
          <span class="ps-mval ps-red">Rs. {{ calc().maxRiskRs | number:'1.0-0' }}</span>
        </div>
        <div class="ps-metric">
          <span class="ps-mlabel">Net R:R · T1 (1.5R)</span>
          <span class="ps-mval ps-green">1:{{ calc().netRR | number:'1.2-2' }} · Rs. {{ calc().t1 | number:'1.2-2' }}</span>
        </div>
      </div>

      <div class="ps-footer">
        <span class="ps-plan">Plan: Book 50% at T1 (Rs. {{ calc().t1 | number:'1.2-2' }}) &amp; move SL to breakeven · Trail 25% runner on 20-EMA</span>
        <button type="button" class="ps-btn" [disabled]="saving() || calc().qty <= 0" (click)="logToJournal()">
          {{ saved() ? '✅ Logged to Journal' : (saving() ? 'Logging…' : '📓 Log to Trade Journal') }}
        </button>
      </div>
    </div>
  `,
  styles: [`
    .ps-card {
      background: rgba(15, 23, 42, 0.72);
      border: 1px solid rgba(148, 163, 184, 0.2);
      border-radius: 10px;
      padding: 12px 14px;
      margin: 12px 0;
    }
    .ps-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
    }
    .ps-title { font-weight: 700; font-size: 13px; color: #f1f5f9; }
    .ps-badge { font-size: 11px; color: #94a3b8; background: rgba(148,163,184,0.12); padding: 2px 8px; border-radius: 99px; }
    .ps-inputs {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(115px, 1fr));
      gap: 8px;
      margin-bottom: 10px;
    }
    .ps-field { display: flex; flex-direction: column; gap: 3px; font-size: 11px; color: #94a3b8; }
    .ps-field input {
      background: rgba(2, 6, 23, 0.7);
      border: 1px solid rgba(148, 163, 184, 0.25);
      border-radius: 6px;
      padding: 5px 8px;
      color: #f8fafc;
      font-family: 'JetBrains Mono', monospace;
      font-size: 12px;
    }
    .ps-metrics {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 8px;
      padding: 8px 0;
      border-top: 1px solid rgba(148,163,184,0.12);
      border-bottom: 1px solid rgba(148,163,184,0.12);
    }
    .ps-metric { display: flex; flex-direction: column; gap: 2px; }
    .ps-mlabel { font-size: 10px; text-transform: uppercase; letter-spacing: 0.04em; color: #94a3b8; }
    .ps-mval { font-size: 13px; font-weight: 700; color: #e2e8f0; font-family: 'JetBrains Mono', monospace; }
    .ps-accent { color: #38bdf8; }
    .ps-green { color: #34d399; }
    .ps-red { color: #f87171; }
    .ps-footer {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 10px;
    }
    .ps-plan { font-size: 11px; color: #cbd5e1; }
    .ps-btn {
      background: #0ea5e9;
      color: #020617;
      border: none;
      border-radius: 6px;
      padding: 6px 12px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
    }
    .ps-btn:disabled { opacity: 0.55; cursor: not-allowed; }
  `],
})
export class PositionSizerComponent implements OnChanges {
  @Input() symbol = '';
  @Input() defaultEntry = 0;
  @Input() defaultStopLoss = 0;
  @Input() defaultTarget = 0;

  capital = signal(500000);
  riskPct = signal(1.0);
  entry = signal(0);
  stopLoss = signal(0);
  target = signal(0);
  saving = signal(false);
  saved = signal(false);

  constructor(private http: HttpClient) {}

  ngOnChanges(_changes: SimpleChanges): void {
    if (this.defaultEntry > 0) this.entry.set(this.defaultEntry);
    if (this.defaultStopLoss > 0) this.stopLoss.set(this.defaultStopLoss);
    if (this.defaultTarget > 0) this.target.set(this.defaultTarget);
    this.saved.set(false);
  }

  onNum(ev: Event, sig: ReturnType<typeof signal<number>>): void {
    const val = Number((ev.target as HTMLInputElement).value);
    if (Number.isFinite(val)) sig.set(val);
    this.saved.set(false);
  }

  calc = computed(() => {
    const cap = Math.max(0, this.capital());
    const rPct = Math.max(0, this.riskPct()) / 100;
    const en = Math.max(0, this.entry());
    const sl = Math.max(0, this.stopLoss());
    const tp = Math.max(0, this.target());
    const costPerSh = en * 0.0038;
    const riskPerSh = Math.max(0.01, (en - sl) + costPerSh);
    const maxRiskBudget = cap * rPct;
    const rawQty = en > sl && en > 0 ? Math.floor(maxRiskBudget / riskPerSh) : 0;
    const maxCapQty = en > 0 ? Math.floor((cap * 0.25) / en) : 0; // 25% single-stock cap
    const qty = Math.max(0, Math.min(rawQty, maxCapQty));
    const deployed = qty * en;
    const allocPct = cap > 0 ? (deployed / cap) * 100 : 0;
    const maxRiskRs = qty * riskPerSh;
    const netRewardPerSh = Math.max(0, (tp - en) - costPerSh);
    const netRR = riskPerSh > 0 ? netRewardPerSh / riskPerSh : 0;
    const t1 = en > sl ? Number((en + 1.5 * (en - sl)).toFixed(2)) : tp;
    return { qty, deployed, allocPct, maxRiskRs, netRR, t1 };
  });

  logToJournal(): void {
    const c = this.calc();
    if (!this.symbol || c.qty <= 0) return;
    this.saving.set(true);
    this.http
      .post(
        '/api/journal/trades',
        {
          symbol: this.symbol,
          side: 'LONG',
          entry_price: this.entry(),
          stop_loss: this.stopLoss(),
          target_price: this.target(),
          quantity: c.qty,
          notes: `Sized via Stox Position Sizer (${this.riskPct()}% risk, T1 Rs.${c.t1})`,
        },
        { headers: { 'X-Stox-Request': '1' } }
      )
      .subscribe({
        next: () => {
          this.saving.set(false);
          this.saved.set(true);
        },
        error: () => {
          this.saving.set(false);
        },
      });
  }
}
