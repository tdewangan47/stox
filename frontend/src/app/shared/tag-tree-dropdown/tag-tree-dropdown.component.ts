import {
  Component,
  ChangeDetectionStrategy,
  ElementRef,
  HostListener,
  Input,
  computed,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { stocksStore, TagTreeGroup } from '../../core/stores/stocks.store';

@Component({
  selector: 'app-tag-tree-dropdown',
  standalone: true,
  imports: [CommonModule, FormsModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="ttd-wrap" [class.ttd-compact]="compact">
      <button
        type="button"
        class="ttd-trigger"
        [class.ttd-active]="selectedTags().length > 0"
        [class.ttd-open]="open()"
        [title]="triggerTooltip()"
        (click)="toggleOpen($event)"
      >
        <span class="ttd-trigger-text">
          <span class="ttd-icon">🏷️</span>
          <span class="ttd-label">{{ triggerLabel() }}</span>
        </span>
        <span class="ttd-trigger-right">
          <span
            *ngIf="selectedTags().length > 0"
            class="ttd-clear-x"
            title="Clear tag filters"
            (click)="clearAll($event)"
          >✕</span>
          <span class="ttd-caret">{{ open() ? '▴' : '▾' }}</span>
        </span>
      </button>

      <div class="ttd-panel" *ngIf="open()" (click)="$event.stopPropagation()">
        <div class="ttd-search-row">
          <input
            type="text"
            class="ttd-search"
            placeholder="🔍 Search tags or sectors..."
            [ngModel]="query()"
            (ngModelChange)="query.set($event)"
          />
          <button
            *ngIf="query()"
            type="button"
            class="ttd-search-clear"
            (click)="query.set('')"
          >✕</button>
        </div>

        <div class="ttd-actions-bar">
          <span class="ttd-meta">
            {{ selectedTags().length === 0 ? 'All stocks (' + stocksStore.stocks().length + ')' : selectedTags().length + ' tag(s) selected' }}
          </span>
          <div class="ttd-action-btns">
            <button
              type="button"
              class="ttd-link-btn"
              (click)="toggleExpandAll()"
            >{{ allExpanded() ? 'Collapse all' : 'Expand all' }}</button>
            <button
              *ngIf="selectedTags().length > 0"
              type="button"
              class="ttd-link-btn ttd-link-danger"
              (click)="clearAll($event)"
            >Clear</button>
          </div>
        </div>

        <div class="ttd-tree">
          @for (group of filteredTree(); track group.id) {
            <div class="ttd-group">
              <div class="ttd-group-row" (click)="toggleGroupExpand(group.id)">
                <span class="ttd-chevron">{{ isExpanded(group.id) ? '▾' : '▸' }}</span>
                <input
                  type="checkbox"
                  class="ttd-cb"
                  [checked]="isGroupAllSelected(group)"
                  [indeterminate]="isGroupIndeterminate(group)"
                  (click)="$event.stopPropagation()"
                  (change)="toggleGroupSelect(group)"
                  [attr.aria-label]="'Select all tags in ' + group.label"
                />
                <span class="ttd-group-label" [title]="group.label">{{ group.label }}</span>
                <span class="ttd-group-count">{{ group.children.length }}</span>
              </div>

              @if (isExpanded(group.id)) {
                <div class="ttd-children">
                  @for (item of group.children; track item.tag) {
                    <label class="ttd-child-row" [class.ttd-child-selected]="isTagSelected(item.tag)">
                      <input
                        type="checkbox"
                        class="ttd-cb"
                        [checked]="isTagSelected(item.tag)"
                        (change)="toggleTag(item.tag)"
                      />
                      <span class="ttd-child-label" [title]="item.tag">{{ item.tag }}</span>
                      <span class="ttd-child-count">{{ item.count }}</span>
                    </label>
                  }
                </div>
              }
            </div>
          } @empty {
            <div class="ttd-empty">No tags match "{{ query() }}"</div>
          }
        </div>
      </div>
    </div>
  `,
  styles: [`
    :host {
      display: block;
      position: relative;
    }

    .ttd-wrap {
      position: relative;
      width: 240px;
    }

    .ttd-wrap.ttd-compact {
      width: 100%;
    }

    .ttd-trigger {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 5px 10px;
      border-radius: 7px;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.12);
      color: #cbd5e1;
      font-size: 0.72rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
      text-align: left;
    }

    .ttd-trigger:hover {
      background: rgba(255, 255, 255, 0.09);
      border-color: rgba(255, 255, 255, 0.22);
    }

    .ttd-trigger.ttd-open,
    .ttd-trigger.ttd-active {
      background: rgba(56, 189, 248, 0.14);
      border-color: rgba(56, 189, 248, 0.45);
      color: #7dd3fc;
    }

    .ttd-trigger-text {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      min-width: 0;
      flex: 1;
    }

    .ttd-icon {
      flex-shrink: 0;
      font-size: 0.74rem;
    }

    .ttd-label {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .ttd-trigger-right {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      flex-shrink: 0;
    }

    .ttd-clear-x {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 16px;
      height: 16px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.1);
      color: #cbd5e1;
      font-size: 0.62rem;
      line-height: 1;
    }

    .ttd-clear-x:hover {
      background: rgba(239, 68, 68, 0.25);
      color: #fca5a5;
    }

    .ttd-caret {
      font-size: 0.66rem;
      opacity: 0.8;
    }

    .ttd-panel {
      position: absolute;
      top: calc(100% + 4px);
      left: 0;
      min-width: 270px;
      width: 100%;
      max-width: 340px;
      background: #0f172a;
      border: 1px solid rgba(255, 255, 255, 0.14);
      border-radius: 10px;
      box-shadow: 0 14px 36px rgba(0, 0, 0, 0.55);
      z-index: 250;
      padding: 8px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }

    .ttd-search-row {
      position: relative;
      display: flex;
      align-items: center;
    }

    .ttd-search {
      width: 100%;
      padding: 6px 26px 6px 9px;
      font-size: 0.74rem;
      border-radius: 6px;
      background: rgba(255, 255, 255, 0.05);
      border: 1px solid rgba(255, 255, 255, 0.12);
      color: #f1f5f9;
      outline: none;
    }

    .ttd-search:focus {
      border-color: #38bdf8;
    }

    .ttd-search-clear {
      position: absolute;
      right: 6px;
      background: none;
      border: none;
      color: #94a3b8;
      font-size: 0.7rem;
      cursor: pointer;
      padding: 2px 4px;
    }

    .ttd-actions-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding: 0 2px 4px;
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
      font-size: 0.68rem;
      color: #94a3b8;
    }

    .ttd-action-btns {
      display: inline-flex;
      align-items: center;
      gap: 8px;
    }

    .ttd-link-btn {
      background: none;
      border: none;
      padding: 0;
      color: #38bdf8;
      font-size: 0.68rem;
      font-weight: 600;
      cursor: pointer;
    }

    .ttd-link-btn:hover {
      text-decoration: underline;
    }

    .ttd-link-danger {
      color: #f87171;
    }

    .ttd-tree {
      max-height: 310px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 2px;
      padding-right: 2px;
      scrollbar-width: thin;
    }

    .ttd-group {
      display: flex;
      flex-direction: column;
    }

    .ttd-group-row {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 5px 6px;
      border-radius: 6px;
      cursor: pointer;
      user-select: none;
      color: #e2e8f0;
      font-size: 0.73rem;
      font-weight: 600;
    }

    .ttd-group-row:hover {
      background: rgba(255, 255, 255, 0.06);
    }

    .ttd-chevron {
      width: 12px;
      font-size: 0.68rem;
      color: #94a3b8;
      flex-shrink: 0;
      text-align: center;
    }

    .ttd-group-label {
      flex: 1;
      min-width: 0;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .ttd-group-count {
      font-size: 0.64rem;
      color: #64748b;
      font-family: 'JetBrains Mono', monospace;
      flex-shrink: 0;
    }

    .ttd-children {
      margin-left: 14px;
      padding-left: 8px;
      border-left: 1px solid rgba(255, 255, 255, 0.08);
      display: flex;
      flex-direction: column;
      gap: 1px;
      margin-bottom: 4px;
    }

    .ttd-child-row {
      display: flex;
      align-items: center;
      gap: 7px;
      padding: 4px 6px;
      border-radius: 5px;
      cursor: pointer;
      user-select: none;
      color: #cbd5e1;
      font-size: 0.72rem;
    }

    .ttd-child-row:hover {
      background: rgba(56, 189, 248, 0.08);
    }

    .ttd-child-row.ttd-child-selected {
      background: rgba(56, 189, 248, 0.14);
      color: #7dd3fc;
      font-weight: 600;
    }

    .ttd-child-label {
      flex: 1;
      min-width: 0;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .ttd-child-count {
      font-size: 0.64rem;
      color: #64748b;
      background: rgba(255, 255, 255, 0.05);
      padding: 1px 5px;
      border-radius: 999px;
      font-family: 'JetBrains Mono', monospace;
      flex-shrink: 0;
    }

    .ttd-cb {
      width: 14px;
      height: 14px;
      padding: 0;
      margin: 0;
      cursor: pointer;
      accent-color: #38bdf8;
      flex-shrink: 0;
    }

    .ttd-empty {
      padding: 14px 8px;
      text-align: center;
      font-size: 0.74rem;
      color: #64748b;
    }

    /* Light Theme */
    :host-context([data-theme='light']) .ttd-trigger {
      background: #f8fafc;
      border-color: #cbd5e1;
      color: #1e293b;
    }
    :host-context([data-theme='light']) .ttd-trigger:hover {
      background: #f1f5f9;
      border-color: #94a3b8;
    }
    :host-context([data-theme='light']) .ttd-trigger.ttd-open,
    :host-context([data-theme='light']) .ttd-trigger.ttd-active {
      background: #e0f2fe;
      border-color: #0284c7;
      color: #0369a1;
    }
    :host-context([data-theme='light']) .ttd-panel {
      background: #ffffff;
      border-color: #cbd5e1;
      box-shadow: 0 12px 30px rgba(15, 23, 42, 0.14);
    }
    :host-context([data-theme='light']) .ttd-search {
      background: #f8fafc;
      border-color: #cbd5e1;
      color: #0f172a;
    }
    :host-context([data-theme='light']) .ttd-actions-bar {
      border-bottom-color: #e2e8f0;
      color: #64748b;
    }
    :host-context([data-theme='light']) .ttd-group-row {
      color: #0f172a;
    }
    :host-context([data-theme='light']) .ttd-group-row:hover {
      background: #f1f5f9;
    }
    :host-context([data-theme='light']) .ttd-children {
      border-left-color: #e2e8f0;
    }
    :host-context([data-theme='light']) .ttd-child-row {
      color: #334155;
    }
    :host-context([data-theme='light']) .ttd-child-row:hover {
      background: #f0f9ff;
    }
    :host-context([data-theme='light']) .ttd-child-row.ttd-child-selected {
      background: #e0f2fe;
      color: #0369a1;
    }
    :host-context([data-theme='light']) .ttd-child-count {
      background: #f1f5f9;
      color: #475569;
    }
  `],
})
export class TagTreeDropdownComponent {
  @Input() compact = false;

  readonly stocksStore = stocksStore;
  open = signal(false);
  query = signal('');
  expandedGroups = signal<Set<string>>(new Set(['indices']));

  constructor(private el: ElementRef<HTMLElement>) {}

  @HostListener('document:click', ['$event'])
  onDocClick(event: MouseEvent): void {
    if (this.open() && !this.el.nativeElement.contains(event.target as Node)) {
      this.open.set(false);
    }
  }

  selectedTags = computed(() => this.stocksStore.filter().tags);

  filteredTree = computed<TagTreeGroup[]>(() => {
    const q = this.query().toLowerCase().trim();
    const groups = this.stocksStore.tagTree();
    if (!q) return groups;

    const result: TagTreeGroup[] = [];
    for (const g of groups) {
      if (g.label.toLowerCase().includes(q)) {
        result.push(g);
        continue;
      }
      const matched = g.children.filter(c => c.tag.toLowerCase().includes(q));
      if (matched.length > 0) {
        result.push({ ...g, children: matched });
      }
    }
    return result;
  });

  allExpanded = computed(() => {
    const groups = this.filteredTree();
    if (groups.length === 0) return false;
    const exp = this.expandedGroups();
    return groups.every(g => exp.has(g.id));
  });

  triggerLabel = computed(() => {
    const tags = this.selectedTags();
    if (tags.length === 0) return 'All Tags';
    if (tags.length === 1) return tags[0];
    return `${tags.length} tags selected`;
  });

  triggerTooltip = computed(() => {
    const tags = this.selectedTags();
    if (tags.length === 0) return 'Filter stocks by tags (tree multiselect)';
    return `Selected tags: ${tags.join(', ')}`;
  });

  toggleOpen(event: MouseEvent): void {
    event.stopPropagation();
    this.open.update(v => !v);
  }

  isExpanded(groupId: string): boolean {
    if (this.query().trim()) return true;
    return this.expandedGroups().has(groupId);
  }

  toggleGroupExpand(groupId: string): void {
    const next = new Set(this.expandedGroups());
    if (next.has(groupId)) next.delete(groupId);
    else next.add(groupId);
    this.expandedGroups.set(next);
  }

  toggleExpandAll(): void {
    if (this.allExpanded()) {
      this.expandedGroups.set(new Set());
    } else {
      this.expandedGroups.set(new Set(this.filteredTree().map(g => g.id)));
    }
  }

  isTagSelected(tag: string): boolean {
    return this.selectedTags().includes(tag);
  }

  isGroupAllSelected(group: TagTreeGroup): boolean {
    const sel = new Set(this.selectedTags());
    return group.children.length > 0 && group.children.every(c => sel.has(c.tag));
  }

  isGroupIndeterminate(group: TagTreeGroup): boolean {
    const sel = new Set(this.selectedTags());
    const count = group.children.filter(c => sel.has(c.tag)).length;
    return count > 0 && count < group.children.length;
  }

  toggleTag(tag: string): void {
    this.stocksStore.toggleTagFilter(tag);
  }

  toggleGroupSelect(group: TagTreeGroup): void {
    const current = new Set(this.selectedTags());
    const allSel = this.isGroupAllSelected(group);
    for (const c of group.children) {
      if (allSel) current.delete(c.tag);
      else current.add(c.tag);
    }
    this.stocksStore.setTagsFilter(Array.from(current));
  }

  clearAll(event: MouseEvent): void {
    event.stopPropagation();
    this.stocksStore.clearTagsFilter();
  }
}
