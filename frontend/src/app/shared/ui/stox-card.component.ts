import { Component, Input, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';

@Component({
  selector: 'stox-card',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="stox-card">
      @if (title) {
        <div class="stox-card-header">
          <div class="stox-card-title">{{ title }}</div>
          <div class="stox-card-actions">
            <ng-content select="[card-actions]"></ng-content>
          </div>
        </div>
      }
      <ng-content></ng-content>
    </div>
  `,
  styles: [`
    :host { display: block; min-width: 0; }
    :host(.stox-card--wide) { grid-column: 1 / -1; }
    .stox-card {
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 10px;
      padding: 12px 14px;
    }
    .stox-card-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 10px;
    }
    .stox-card-title {
      font-size: 0.78rem;
      font-weight: 700;
      color: #7dd3fc;
    }
    .stox-card-actions {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }

    :host-context([data-theme='light']) .stox-card {
      background: var(--bg-card, #ffffff);
      border-color: rgba(41, 37, 36, 0.12);
    }
    :host-context([data-theme='light']) .stox-card-title {
      color: #0369a1;
    }
  `]
})
export class StoxCardComponent {
  @Input() title = '';
}
