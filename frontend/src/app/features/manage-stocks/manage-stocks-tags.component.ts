/**
 * Unified Manage Stocks & Tags Page.
 * Combines Manage Stocks (Enable / Disable symbols) and Manage Tags into one
 * tabbed workspace so users manage their universe and tags in one place.
 */

import { Component, inject, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute } from '@angular/router';
import { ManageStocksComponent } from './manage-stocks.component';
import { TagManagerComponent } from '../tags/tag-manager.component';

type ManageTab = 'stocks' | 'tags';

@Component({
  selector: 'app-manage-stocks-tags',
  standalone: true,
  imports: [CommonModule, ManageStocksComponent, TagManagerComponent],
  template: `
    <div class="stox-table-page">
      <div class="manage-tabs-bar">
        <button
          type="button"
          class="manage-tab-btn"
          [class.active]="activeTab() === 'stocks'"
          (click)="activeTab.set('stocks')"
        >
          <span>⚙️</span> Manage Stocks
          <span class="tab-pill">Enable / Disable</span>
        </button>
        <button
          type="button"
          class="manage-tab-btn"
          [class.active]="activeTab() === 'tags'"
          (click)="activeTab.set('tags')"
        >
          <span>🏷️</span> Manage Tags
          <span class="tab-pill">Groups &amp; Labels</span>
        </button>
      </div>

      @if (activeTab() === 'stocks') {
        <app-manage-stocks></app-manage-stocks>
      } @else {
        <app-tag-manager></app-tag-manager>
      }
    </div>
  `,
  styles: [`
    .manage-tabs-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      padding: 6px;
      background: rgba(15, 23, 42, 0.72);
      border: 1px solid rgba(148, 163, 184, 0.18);
      border-radius: 10px;
      width: fit-content;
    }

    .manage-tab-btn {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 7px 14px;
      border-radius: 7px;
      border: 1px solid transparent;
      background: transparent;
      color: #94a3b8;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }

    .manage-tab-btn:hover {
      color: #f8fafc;
      background: rgba(255, 255, 255, 0.05);
    }

    .manage-tab-btn.active {
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.18), rgba(99, 102, 241, 0.16));
      border-color: rgba(56, 189, 248, 0.4);
      color: #f8fafc;
    }

    .tab-pill {
      font-size: 0.65rem;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 999px;
      background: rgba(148, 163, 184, 0.14);
      color: #cbd5e1;
    }

    .manage-tab-btn.active .tab-pill {
      background: rgba(56, 189, 248, 0.2);
      color: #7dd3fc;
    }

    :host-context([data-theme='light']) .manage-tabs-bar {
      background: #f1f5f9;
      border-color: #cbd5e1;
    }

    :host-context([data-theme='light']) .manage-tab-btn {
      color: #475569;
    }

    :host-context([data-theme='light']) .manage-tab-btn:hover {
      color: #0f172a;
      background: rgba(15, 23, 42, 0.05);
    }

    :host-context([data-theme='light']) .manage-tab-btn.active {
      background: #ffffff;
      border-color: #38bdf8;
      color: #0f172a;
      box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08);
    }

    :host-context([data-theme='light']) .tab-pill {
      background: #e2e8f0;
      color: #475569;
    }

    :host-context([data-theme='light']) .manage-tab-btn.active .tab-pill {
      background: #e0f2fe;
      color: #0369a1;
    }
  `],
})
export class ManageStocksTagsComponent {
  private route = inject(ActivatedRoute);
  readonly activeTab = signal<ManageTab>(
    this.route.snapshot.data['defaultTab'] === 'tags' ? 'tags' : 'stocks',
  );
}
