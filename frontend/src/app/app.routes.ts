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
        loadComponent: () =>
          import('./features/tags/tag-manager.component').then(m => m.TagManagerComponent),
      },
      {
        path: 'history',
        loadComponent: () =>
          import('./features/history/signal-history.component').then(m => m.SignalHistoryComponent),
      },
      {
        path: 'swing5d',
        loadComponent: () =>
          import('./features/swing-5d/swing-5d.component').then(m => m.Swing5dComponent),
      },
      {
        path: 'stats',
        loadComponent: () =>
          import('./features/stats/stats.component').then(m => m.StatsComponent),
      },
      {
        path: 'manage-stocks',
        loadComponent: () =>
          import('./features/manage-stocks/manage-stocks.component').then(m => m.ManageStocksComponent),
      },
    ],
  },
  { path: '**', redirectTo: 'watchlist' },
];
