import { Component, Input, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { StoxTone } from './stox-ui.types';

@Component({
  selector: 'stox-badge',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span
      class="stox-badge"
      [ngClass]="['tone-' + tone, 'size-' + size]"
      [class.is-mono]="mono"
      [class.is-pill]="pill"
    >
      <ng-content></ng-content>
    </span>
  `,
  styles: [`
    :host {
      display: inline-flex;
      width: fit-content;
      align-self: flex-start;
    }
    .stox-badge {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      width: fit-content;
      white-space: nowrap;
      border-radius: 6px;
      border: 1px solid transparent;
      font-weight: 600;
      line-height: 1.35;
    }
    .size-sm { padding: 2px 7px; font-size: 0.7rem; }
    .size-md { padding: 3px 10px; font-size: 0.75rem; }
    .is-mono { font-family: 'JetBrains Mono', monospace; font-variant-numeric: tabular-nums; }
    .is-pill { border-radius: 999px; }

    .tone-neutral { background: var(--tone-neutral-bg, rgba(148, 163, 184, 0.08)); color: var(--tone-neutral-fg, #aeb8c6); border-color: var(--tone-neutral-border, rgba(148, 163, 184, 0.16)); }
    .tone-info    { background: var(--tone-info-bg, rgba(124, 185, 220, 0.09));    color: var(--tone-info-fg, #7cb9dc);    border-color: var(--tone-info-border, rgba(124, 185, 220, 0.20)); }
    .tone-success { background: var(--tone-success-bg, rgba(110, 196, 167, 0.09)); color: var(--tone-success-fg, #6ec4a7); border-color: var(--tone-success-border, rgba(110, 196, 167, 0.20)); }
    .tone-warning { background: var(--tone-warning-bg, rgba(217, 181, 116, 0.10)); color: var(--tone-warning-fg, #d9b574); border-color: var(--tone-warning-border, rgba(217, 181, 116, 0.22)); }
    .tone-danger  { background: var(--tone-danger-bg, rgba(217, 138, 140, 0.09));  color: var(--tone-danger-fg, #d98a8c);  border-color: var(--tone-danger-border, rgba(217, 138, 140, 0.20)); }
    .tone-purple  { background: var(--tone-purple-bg, rgba(179, 157, 219, 0.09));  color: var(--tone-purple-fg, #b39ddb);  border-color: var(--tone-purple-border, rgba(179, 157, 219, 0.20)); }
  `]
})
export class StoxBadgeComponent {
  @Input() tone: StoxTone = 'neutral';
  @Input() size: 'sm' | 'md' = 'sm';
  @Input() mono = false;
  @Input() pill = false;
}
