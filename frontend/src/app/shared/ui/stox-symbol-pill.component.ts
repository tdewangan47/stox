import { Component, Input, Output, EventEmitter, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';

@Component({
  selector: 'stox-symbol-pill',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (clickable) {
      <button
        type="button"
        class="stox-sym-pill"
        [class.tone-success]="tone === 'success'"
        (click)="pillClick.emit($event)"
      >
        <span>{{ symbol }}</span>
        @if (showArrow) {
          <span class="arrow">↗</span>
        }
      </button>
    } @else {
      <span class="stox-sym-pill is-static" [class.tone-success]="tone === 'success'">
        <span>{{ symbol }}</span>
      </span>
    }
  `,
  styles: [`
    :host {
      display: inline-flex;
      width: fit-content;
      align-self: flex-start;
    }
    .stox-sym-pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      width: fit-content;
      max-width: 100%;
      white-space: nowrap;
      padding: 2px 8px;
      border-radius: 6px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.73rem;
      font-weight: 600;
      line-height: 1.35;
      cursor: pointer;
      background: var(--tone-info-bg, rgba(124, 185, 220, 0.09));
      border: 1px solid var(--tone-info-border, rgba(124, 185, 220, 0.20));
      color: var(--tone-info-fg, #7cb9dc);
    }
    .stox-sym-pill.is-static { cursor: default; }
    .stox-sym-pill.tone-success {
      background: var(--tone-success-bg, rgba(110, 196, 167, 0.09));
      border-color: var(--tone-success-border, rgba(110, 196, 167, 0.20));
      color: var(--tone-success-fg, #6ec4a7);
    }
    .arrow { font-size: 0.68rem; opacity: 0.8; }
  `]
})
export class StoxSymbolPillComponent {
  @Input() symbol = '';
  @Input() tone: 'info' | 'success' = 'info';
  @Input() showArrow = false;
  @Input() clickable = true;
  @Output() pillClick = new EventEmitter<Event>();
}
