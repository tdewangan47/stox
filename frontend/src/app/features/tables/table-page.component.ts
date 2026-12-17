/**
 * Dedicated full-page wrapper for individual Stox data tables.
 * Each table (Trigger Alerts, 2:00 PM BTST, Quick Picks, Pre-Breakout Radar,
 * Top 10 Fundamental Picks) renders on its own standalone route.
 */

import { Component, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { TriggerAlertsBannerComponent } from '../dashboard/trigger-alerts-banner.component';
import { Btst2pmTableComponent } from '../dashboard/btst-2pm-table.component';
import { QuickPicksTableComponent } from '../dashboard/quick-picks-table.component';
import { PreBreakoutRadarComponent } from '../dashboard/pre-breakout-radar.component';
import { FundamentalPicksTableComponent } from '../dashboard/fundamental-picks-table.component';

export type StoxTableType =
  | 'triggers'
  | 'btst-2pm'
  | 'quick-picks'
  | 'pre-breakout'
  | 'fundamentals';

@Component({
  selector: 'app-table-page',
  standalone: true,
  imports: [
    CommonModule,
    TriggerAlertsBannerComponent,
    Btst2pmTableComponent,
    QuickPicksTableComponent,
    PreBreakoutRadarComponent,
    FundamentalPicksTableComponent,
  ],
  template: `
    <div class="stox-table-page">
      @switch (tableType) {
        @case ('triggers') {
          <app-trigger-alerts-banner></app-trigger-alerts-banner>
        }
        @case ('btst-2pm') {
          <app-btst-2pm-table></app-btst-2pm-table>
        }
        @case ('quick-picks') {
          <app-quick-picks-table></app-quick-picks-table>
        }
        @case ('pre-breakout') {
          <app-pre-breakout-radar></app-pre-breakout-radar>
        }
        @case ('fundamentals') {
          <app-fundamental-picks-table></app-fundamental-picks-table>
        }
      }
    </div>
  `,
})
export class TablePageComponent {
  private route = inject(ActivatedRoute);
  readonly tableType: StoxTableType =
    (this.route.snapshot.data['tableType'] as StoxTableType) || 'btst-2pm';
}
