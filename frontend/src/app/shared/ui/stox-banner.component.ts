import { Component, Input, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';

@Component({
  selector: 'stox-banner',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="stox-banner-wrap">
      <div class="stox-banner-card" [class.stox-banner-card--emerald]="tone === 'emerald'">
        <div class="stox-banner-header">
          <div class="stox-banner-title-block">
            <h2 class="stox-banner-heading">{{ heading }}</h2>
            @if (subtitle) {
              <div class="stox-banner-sub">{{ subtitle }}</div>
            }
          </div>
          <div class="stox-banner-controls">
            <ng-content select="[actions]"></ng-content>
          </div>
        </div>
        <ng-content select="[meta]"></ng-content>
      </div>
    </div>
  `,
  styles: [`
    :host { display: block; width: 100%; }
  `]
})
export class StoxBannerComponent {
  @Input() heading = '';
  @Input() subtitle = '';
  @Input() tone: 'info' | 'emerald' = 'info';
}
