import { Component, Input, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';

@Component({
  selector: 'stox-status-box',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="stox-status-box" [ngClass]="'tone-' + tone">
      <ng-content></ng-content>
    </div>
  `,
  styles: [`
    :host { display: block; width: 100%; }
    .stox-status-box {
      padding: 20px 24px;
      text-align: center;
      border-radius: 12px;
      font-size: 0.84rem;
      font-weight: 600;
      border: 1px solid var(--tone-neutral-border, rgba(148, 163, 184, 0.16));
      background: var(--tone-neutral-bg, rgba(148, 163, 184, 0.08));
      color: var(--tone-neutral-fg, #aeb8c6);
    }
    .tone-loading {
      color: var(--tone-info-fg, #7cb9dc);
      border-color: var(--tone-info-border, rgba(124, 185, 220, 0.20));
      background: var(--tone-info-bg, rgba(124, 185, 220, 0.09));
    }
    .tone-error {
      color: var(--tone-danger-fg, #d98a8c);
      border-color: var(--tone-danger-border, rgba(217, 138, 140, 0.20));
      background: var(--tone-danger-bg, rgba(217, 138, 140, 0.09));
    }
  `]
})
export class StoxStatusBoxComponent {
  @Input() tone: 'loading' | 'empty' | 'error' = 'empty';
}
