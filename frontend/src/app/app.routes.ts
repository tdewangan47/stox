import { Routes } from '@angular/router';
import { ShellComponent } from './features/shell/shell.component';

export const APP_ROUTES: Routes = [
  {
    path: '',
    component: ShellComponent,
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'watchlist' },
      {
        path: 'command-center',
        loadComponent: () =>
          import('./features/command-center/command-center.component').then(m => m.CommandCenterComponent),
      },
      {
        path: 'watchlist',
        loadComponent: () =>
          import('./features/dashboard/dashboard.component').then(m => m.DashboardComponent),
      },
      {
        path: 'analyze',
        loadComponent: () =>
          import('./features/analyze-preview/analyze-preview.component').then(m => m.AnalyzePreviewComponent),
      },
      {
        path: 'screener',
        loadComponent: () =>
          import('./features/screener/pattern-screener.component').then(m => m.PatternScreenerComponent),
      },
      {
        path: 'sector-cycles',
        loadComponent: () =>
          import('./features/sector-cycles/sector-cycles.component').then(m => m.SectorCyclesComponent),
      },
      {
        path: 'sector-map',
        loadComponent: () =>
          import('./features/sector-map/sector-map.component').then(m => m.SectorMapComponent),
      },
      {
        path: 'sector',
        loadComponent: () =>
          import('./features/sector-research/sector-research.component').then(m => m.SectorResearchComponent),
      },
      {
        path: 'catalysts',
        loadComponent: () =>
          import('./features/catalyst-radar/catalyst-radar.component').then(m => m.CatalystRadarComponent),
      },
      {
        path: 'tags',
        data: { defaultTab: 'tags' },
        loadComponent: () =>
          import('./features/manage-stocks/manage-stocks-tags.component').then(m => m.ManageStocksTagsComponent),
      },
      {
        path: 'history',
        loadComponent: () =>
          import('./features/history/signal-history.component').then(m => m.SignalHistoryComponent),
      },
      {
        path: 'journal',
        loadComponent: () =>
          import('./features/journal/trade-journal.component').then(m => m.TradeJournalComponent),
      },
      {
        path: 'swing5d',
        loadComponent: () =>
          import('./features/swing-5d/swing-5d.component').then(m => m.Swing5dComponent),
      },
      {
        path: 'table-triggers',
        data: { tableType: 'triggers' },
        loadComponent: () =>
          import('./features/tables/table-page.component').then(m => m.TablePageComponent),
      },
      {
        path: 'table-btst-2pm',
        data: { tableType: 'btst-2pm' },
        loadComponent: () =>
          import('./features/tables/table-page.component').then(m => m.TablePageComponent),
      },
      {
        path: 'table-quick-picks',
        data: { tableType: 'quick-picks' },
        loadComponent: () =>
          import('./features/tables/table-page.component').then(m => m.TablePageComponent),
      },
      {
        path: 'table-pre-breakout',
        data: { tableType: 'pre-breakout' },
        loadComponent: () =>
          import('./features/tables/table-page.component').then(m => m.TablePageComponent),
      },
      {
        path: 'table-fundamentals',
        data: { tableType: 'fundamentals' },
        loadComponent: () =>
          import('./features/tables/table-page.component').then(m => m.TablePageComponent),
      },
      {
        path: 'stats',
        loadComponent: () =>
          import('./features/stats/stats.component').then(m => m.StatsComponent),
      },
      {
        path: 'manage-stocks',
        data: { defaultTab: 'stocks' },
        loadComponent: () =>
          import('./features/manage-stocks/manage-stocks-tags.component').then(m => m.ManageStocksTagsComponent),
      },
    ],
  },
  { path: '**', redirectTo: 'watchlist' },
];
