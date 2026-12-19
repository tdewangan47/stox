import { Component, OnInit, Output, EventEmitter, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../../core/services/api.service';

interface KiteStatus {
  configured: boolean;
  has_api_key: boolean;
  has_api_secret: boolean;
  has_token: boolean;
  token_created: string | null;
  token_user: string | null;
  token_valid_today: boolean;
  login_url: string | null;
  mode: string;
}

@Component({
  selector: 'app-kite-session-modal',
  standalone: true,
  imports: [CommonModule, FormsModule],
  template: `
    <div class="modal-overlay" (click)="close.emit()">
      <div class="modal-card kite-modal" (click)="$event.stopPropagation()">
        <div class="km-header">
          <div>
            <h3>🔑 Zerodha Kite Session</h3>
            <div class="km-sub">Strictly Read-Only Advisory Mode (live quotes &amp; delivery holdings only)</div>
          </div>
          <button type="button" class="km-close" (click)="close.emit()">✕</button>
        </div>

        @if (loading()) {
          <div class="km-loading">Checking Kite session status…</div>
        } @else if (status(); as s) {
          <div class="km-status-row">
            @if (s.token_valid_today) {
              <span class="km-badge ok">✓ Active Today</span>
            } @else if (s.has_token) {
              <span class="km-badge warn">⏳ Token Expired (Refresh Daily)</span>
            } @else {
              <span class="km-badge muted">Not Connected</span>
            }
            @if (s.token_user) {
              <span class="km-meta">User: {{ s.token_user }}</span>
            }
            @if (s.token_created) {
              <span class="km-meta">Saved: {{ s.token_created.replace('T', ' ').slice(0, 16) }}</span>
            }
          </div>

          <!-- Step 1: Login Link -->
          <div class="km-step">
            <div class="km-step-title">Step 1 — Sign in with Zerodha</div>
            @if (s.login_url) {
              <a class="km-login-link" [href]="s.login_url" target="_blank" rel="noopener noreferrer">
                Open Zerodha Kite Login ↗
              </a>
            } @else {
              <div class="km-hint">
                Set <code>KITE_API_KEY</code> and <code>KITE_API_SECRET</code> in your <code>.env</code> file, or enter them once below.
              </div>
            }
          </div>

          <!-- Optional one-time credentials if not in .env -->
          @if (!s.has_api_key || !s.has_api_secret) {
            <div class="km-creds">
              @if (!s.has_api_key) {
                <label class="km-label">
                  Kite API Key
                  <input type="text" [(ngModel)]="apiKey" placeholder="Your Kite API Key" />
                </label>
              }
              @if (!s.has_api_secret) {
                <label class="km-label">
                  Kite API Secret (one-time, never saved to disk)
                  <input type="password" [(ngModel)]="apiSecret" placeholder="Your Kite API Secret" />
                </label>
              }
            </div>
          }

          <!-- Step 2: Paste request_token -->
          <div class="km-step">
            <div class="km-step-title">Step 2 — Paste Redirect URL or Request Token</div>
            <input
              type="text"
              class="km-input"
              [(ngModel)]="requestToken"
              placeholder="Paste full redirect URL (?request_token=...) or raw request_token"
              (keyup.enter)="submit()"
            />
          </div>

          @if (error()) {
            <div class="km-error">⚠️ {{ error() }}</div>
          }
          @if (success()) {
            <div class="km-success">✅ {{ success() }}</div>
          }

          <div class="km-footer">
            <span class="km-safety">🛡️ Zero order placement. API secret is never written to disk.</span>
            <button
              type="button"
              class="km-submit"
              [disabled]="submitting() || !requestToken.trim()"
              (click)="submit()"
            >
              {{ submitting() ? 'Activating…' : 'Activate Read-Only Session' }}
            </button>
          </div>
        }
      </div>
    </div>
  `,
  styles: [`
    .modal-overlay {
      position: fixed; inset: 0; z-index: 1200;
      background: rgba(2, 6, 23, 0.65); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center; padding: 16px;
    }
    .kite-modal {
      width: 100%; max-width: 520px; border-radius: 14px; padding: 20px;
      background: var(--bg-card, #0f172a); border: 1px solid var(--border-card, #1e293b);
      color: var(--text-main, #f1f5f9); display: flex; flex-direction: column; gap: 14px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.4);
    }
    .km-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
    .km-header h3 { margin: 0; font-size: 17px; }
    .km-sub { font-size: 12px; color: var(--text-muted, #94a3b8); margin-top: 2px; }
    .km-close {
      background: transparent; border: 1px solid var(--border-card, #334155);
      color: var(--text-muted, #94a3b8); width: 28px; height: 28px; border-radius: 6px; cursor: pointer;
    }
    .km-status-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .km-badge { font-size: 11.5px; font-weight: 700; padding: 3px 10px; border-radius: 999px; }
    .km-badge.ok { background: #1b7a56; color: #fff; }
    .km-badge.warn { background: #e8d5b0; color: #5c3d0e; }
    .km-badge.muted { background: rgba(148,163,184,0.2); color: var(--text-muted, #94a3b8); }
    .km-meta { font-size: 11.5px; color: var(--text-muted, #94a3b8); }
    .km-step { display: flex; flex-direction: column; gap: 6px; }
    .km-step-title { font-size: 12.5px; font-weight: 600; color: var(--text-main); }
    .km-login-link {
      display: inline-block; align-self: flex-start; padding: 8px 14px; border-radius: 8px;
      background: #3b5998; color: #fff !important; text-decoration: none !important;
      font-size: 13px; font-weight: 600;
    }
    .km-creds { display: flex; flex-direction: column; gap: 8px; }
    .km-label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--text-muted); }
    .km-input, .km-label input { width: 100%; box-sizing: border-box; }
    .km-hint { font-size: 12px; color: var(--text-muted); line-height: 1.45; }
    .km-error { padding: 8px 12px; border-radius: 8px; background: rgba(184,59,59,0.14); color: var(--accent-red); font-size: 12.5px; }
    .km-success { padding: 8px 12px; border-radius: 8px; background: rgba(27,122,86,0.16); color: var(--accent-green); font-size: 12.5px; }
    .km-footer { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; padding-top: 6px; border-top: 1px solid var(--border-card); }
    .km-safety { font-size: 11px; color: var(--text-muted); }
    .km-submit {
      padding: 8px 16px; border-radius: 8px; border: none; cursor: pointer;
      background: #1b7a56; color: #fff; font-weight: 600; font-size: 13px;
    }
    .km-submit:disabled { opacity: 0.5; cursor: not-allowed; }
    .km-loading { font-size: 13px; color: var(--text-muted); padding: 12px 0; }
  `]
})
export class KiteSessionModalComponent implements OnInit {
  @Output() close = new EventEmitter<void>();

  status = signal<KiteStatus | null>(null);
  loading = signal(true);
  submitting = signal(false);
  error = signal<string | null>(null);
  success = signal<string | null>(null);

  requestToken = '';
  apiKey = '';
  apiSecret = '';

  ngOnInit(): void {
    void this.loadStatus();
  }

  async loadStatus(): Promise<void> {
    this.loading.set(true);
    try {
      const res = await ApiService.getKiteStatus();
      this.status.set(res);
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to check Kite status');
    } finally {
      this.loading.set(false);
    }
  }

  async submit(): Promise<void> {
    if (!this.requestToken.trim() || this.submitting()) return;
    this.submitting.set(true);
    this.error.set(null);
    this.success.set(null);
    try {
      const res = await ApiService.exchangeKiteSession(
        this.requestToken.trim(),
        this.apiKey.trim(),
        this.apiSecret.trim(),
      );
      if (res && res.status === 'ok') {
        this.success.set(res.message || 'Kite session activated.');
        this.requestToken = '';
        this.apiSecret = '';
        await this.loadStatus();
      } else {
        this.error.set(res?.message || 'Failed to activate Kite session.');
      }
    } catch (e: any) {
      this.error.set(e?.message || 'Failed to activate Kite session.');
    } finally {
      this.submitting.set(false);
    }
  }
}
