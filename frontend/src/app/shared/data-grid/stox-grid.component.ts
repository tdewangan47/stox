import {
  Component,
  ElementRef,
  EventEmitter,
  Input,
  Output,
  TemplateRef,
  ViewChild,
  ViewEncapsulation,
  computed,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import {
  ColumnDef,
  FlexRender,
  RowData,
  SortingState,
  createSortedRowModel,
  injectTable,
  rowSortingFeature,
  sortFn_alphanumeric,
  sortFn_basic,
  tableFeatures,
} from '@tanstack/angular-table';

export interface StoxGridColumn<T = any> {
  id: string;
  header: string;
  accessorFn?: (row: T, index: number) => any;
  cellTemplate?: TemplateRef<{ $implicit: T; row: T; index: number }>;
  sortable?: boolean;
  align?: 'left' | 'right' | 'center';
  headerClass?: string;
  cellClass?: string;
}

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: {
    alphanumeric: sortFn_alphanumeric,
    basic: sortFn_basic,
  },
});

@Component({
  selector: 'app-stox-grid',
  standalone: true,
  imports: [CommonModule, FlexRender],
  encapsulation: ViewEncapsulation.None,
  template: `
    @if (showCopyButton && _data().length > 0) {
      <div class="stox-grid-toolbar">
        <button
          type="button"
          class="stox-grid-copy-btn"
          [class.copied]="copied()"
          (click)="copyTableFormatted($event)"
          title="Copy table formatted as Markdown"
        >
          {{ copied() ? '✓ Copied' : '📋 Copy Table' }}
        </button>
      </div>
    }
    <div
      class="stox-grid-wrap"
      [class.stox-grid-scroll]="maxVisibleRows > 0"
      [style.max-height.px]="maxVisibleRows > 0 ? headerHeightPx + maxVisibleRows * rowHeightPx : null"
    >
      <table #gridTable class="stox-grid-table">
        <thead>
          @for (headerGroup of table.getHeaderGroups(); track headerGroup.id) {
            <tr>
              @for (header of headerGroup.headers; track header.id) {
                <th
                  [class]="colHeaderClass(header.id)"
                  [class.sortable]="header.column.getCanSort()"
                  [class.sorted]="!!header.column.getIsSorted()"
                  [style.text-align]="colAlign(header.id)"
                  (click)="header.column.getCanSort() && header.column.toggleSorting()"
                  [title]="header.column.getCanSort() ? 'Click to sort' : ''"
                >
                  <span class="th-inner">
                    <ng-container *flexRender="header.column.columnDef.header; props: header.getContext(); let h">
                      {{ h }}
                    </ng-container>
                    @if (header.column.getCanSort()) {
                      <span class="sort-ind">
                        {{ header.column.getIsSorted() === 'asc' ? '▲' : header.column.getIsSorted() === 'desc' ? '▼' : '⇅' }}
                      </span>
                    }
                  </span>
                </th>
              }
            </tr>
          }
        </thead>
        <tbody>
          @for (row of table.getRowModel().rows; track row.id) {
            <tr
              [class]="getRowClass(row.original, row.index)"
              [class.row-clickable]="clickable"
              [attr.data-symbol]="rowSymbolFn ? rowSymbolFn(row.original) : null"
              (click)="clickable && rowClick.emit(row.original)"
            >
              @for (cell of row.getAllCells(); track cell.id) {
                <td [style.text-align]="colAlign(cell.column.id)" [class]="colCellClass(cell.column.id)">
                  @if (colTemplate(cell.column.id); as tpl) {
                    <ng-container
                      [ngTemplateOutlet]="tpl"
                      [ngTemplateOutletContext]="{ $implicit: row.original, row: row.original, index: row.index }"
                    ></ng-container>
                  } @else {
                    <ng-container *flexRender="cell.column.columnDef.cell; props: cell.getContext(); let v">
                      {{ v }}
                    </ng-container>
                  }
                </td>
              }
            </tr>
          } @empty {
            @if (emptyText) {
              <tr>
                <td [attr.colspan]="_columns().length || 1" class="stox-grid-empty">{{ emptyText }}</td>
              </tr>
            }
          }
        </tbody>
      </table>
    </div>
  `,
})
export class StoxGridComponent<T extends RowData = any> {
  private _data = signal<T[]>([]);
  protected _columns = signal<StoxGridColumn<T>[]>([]);
  sorting = signal<SortingState>([]);
  copied = signal(false);
  private copyTimer: ReturnType<typeof setTimeout> | null = null;

  @ViewChild('gridTable') gridTable?: ElementRef<HTMLTableElement>;

  @Input() set data(val: T[]) {
    this._data.set(val || []);
  }
  @Input() set columns(val: StoxGridColumn<T>[]) {
    this._columns.set(val || []);
  }
  @Input() set defaultSort(val: SortingState) {
    this.sorting.set(val || []);
  }
  @Input() clickable = true;
  @Input() showCopyButton = true;
  @Input() emptyText = '';
  /** When > 0, the grid scrolls vertically and shows about this many rows at a time (sticky header). */
  @Input() maxVisibleRows = 0;
  @Input() rowHeightPx = 58;
  @Input() headerHeightPx = 40;
  @Input() rowClass?: (row: T, index: number) => string;
  @Input() rowSymbolFn?: (row: T) => string | null;
  @Output() rowClick = new EventEmitter<T>();

  private colMap = computed(() => {
    const m = new Map<string, StoxGridColumn<T>>();
    for (const c of this._columns()) m.set(c.id, c);
    return m;
  });

  private tanstackColumns = computed<ColumnDef<typeof features, any, any>[]>(() =>
    this._columns().map(col => ({
      id: col.id,
      header: col.header,
      accessorFn: col.accessorFn ?? ((row: any) => row?.[col.id]),
      enableSorting: col.sortable !== false,
    }))
  );

  table = injectTable<typeof features, any>(() => ({
    features,
    data: this._data(),
    columns: this.tanstackColumns(),
    state: {
      sorting: this.sorting(),
    },
    onSortingChange: updater => {
      this.sorting.set(typeof updater === 'function' ? updater(this.sorting()) : updater);
    },
  }));

  colTemplate(id: string): TemplateRef<any> | undefined {
    return this.colMap().get(id)?.cellTemplate;
  }

  colAlign(id: string): string {
    return this.colMap().get(id)?.align || 'left';
  }

  colHeaderClass(id: string): string {
    return this.colMap().get(id)?.headerClass || '';
  }

  colCellClass(id: string): string {
    return this.colMap().get(id)?.cellClass || '';
  }

  getRowClass(row: T, index: number): string {
    return this.rowClass ? this.rowClass(row, index) : '';
  }

  async copyTableFormatted(e: Event): Promise<void> {
    e.stopPropagation();
    const tableEl = this.gridTable?.nativeElement;
    if (!tableEl) return;

    const cleanCell = (raw: string): string =>
      raw
        .replace(/[▲▼⇅↗]/g, '')
        .replace(/\s+/g, ' ')
        .trim()
        .replace(/\|/g, '\\|');

    const headers = Array.from(tableEl.querySelectorAll('thead tr th')).map(th =>
      cleanCell((th as HTMLElement).innerText || th.textContent || '')
    );
    const bodyRows = Array.from(tableEl.querySelectorAll('tbody tr')).map(tr =>
      Array.from(tr.querySelectorAll('td')).map(td =>
        cleanCell((td as HTMLElement).innerText || td.textContent || '')
      )
    );

    if (!headers.length || !bodyRows.length) return;

    const lines: string[] = [
      `| ${headers.join(' | ')} |`,
      `| ${headers.map(() => '---').join(' | ')} |`,
      ...bodyRows.map(cells => `| ${cells.join(' | ')} |`),
    ];
    const formatted = lines.join('\n');

    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(formatted);
      } else {
        this.fallbackCopyText(formatted);
      }
    } catch {
      this.fallbackCopyText(formatted);
    }

    this.copied.set(true);
    if (this.copyTimer) clearTimeout(this.copyTimer);
    this.copyTimer = setTimeout(() => this.copied.set(false), 1800);
  }

  private fallbackCopyText(text: string): void {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    try {
      document.execCommand('copy');
    } finally {
      document.body.removeChild(ta);
    }
  }
}
