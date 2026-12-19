import {
  Component,
  ElementRef,
  Input,
  OnChanges,
  OnDestroy,
  AfterViewInit,
  SimpleChanges,
  ViewChild,
  ChangeDetectionStrategy,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import {
  createChart,
  CandlestickSeries,
  LineSeries,
  HistogramSeries,
  IChartApi,
  ColorType,
  CrosshairMode,
  LineStyle,
} from 'lightweight-charts';
import { Candle } from '../../core/models/stock.model';

@Component({
  selector: 'app-tv-chart',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="tv-chart-shell">
      <div class="tv-chart-header" *ngIf="symbol">
        <span class="tv-sym">{{ symbol }}</span>
        <span class="tv-hint">Scroll to zoom · Drag to pan · TradingView Lightweight Charts</span>
      </div>
      <div #chartHost class="tv-chart-host" [style.height.px]="height"></div>
    </div>
  `,
  styles: [`
    .tv-chart-shell {
      width: 100%;
      border-radius: 10px;
      overflow: hidden;
      border: 1px solid var(--border-subtle, rgba(148,163,184,0.18));
      background: #0b1120;
    }
    .tv-chart-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 6px 12px;
      font-size: 11px;
      color: #94a3b8;
      border-bottom: 1px solid rgba(148,163,184,0.12);
    }
    .tv-sym {
      font-weight: 700;
      color: #e2e8f0;
      letter-spacing: 0.03em;
    }
    .tv-chart-host {
      width: 100%;
      position: relative;
    }
  `],
})
export class TvChartComponent implements AfterViewInit, OnChanges, OnDestroy {
  @ViewChild('chartHost', { static: true }) chartHost!: ElementRef<HTMLDivElement>;

  @Input() candles: Candle[] = [];
  @Input() symbol = '';
  @Input() height = 340;
  @Input() targetPrice: number | null = null;
  @Input() stopLoss: number | null = null;
  @Input() entryPrice: number | null = null;

  private chart: IChartApi | null = null;
  private resizeObs: ResizeObserver | null = null;

  ngAfterViewInit(): void {
    this.renderChart();
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObs = new ResizeObserver(() => {
        if (this.chart && this.chartHost?.nativeElement) {
          this.chart.applyOptions({ width: this.chartHost.nativeElement.clientWidth });
        }
      });
      this.resizeObs.observe(this.chartHost.nativeElement);
    }
  }

  ngOnChanges(_changes: SimpleChanges): void {
    if (this.chartHost?.nativeElement) {
      this.renderChart();
    }
  }

  ngOnDestroy(): void {
    this.resizeObs?.disconnect();
    this.chart?.remove();
    this.chart = null;
  }

  private renderChart(): void {
    const host = this.chartHost?.nativeElement;
    if (!host) return;

    if (this.chart) {
      this.chart.remove();
      this.chart = null;
    }

    const rows = (this.candles || [])
      .map((c: any) => {
        const rawDate = String(c.DATE || c.TRADE_DATE || c.date || '').slice(0, 10);
        const o = Number(c.OPEN_PRICE ?? c.open ?? 0);
        const h = Number(c.HIGH_PRICE ?? c.high ?? 0);
        const l = Number(c.LOW_PRICE ?? c.low ?? 0);
        const cl = Number(c.CLOSE_PRICE ?? c.close ?? 0);
        const v = Number(c.VOLUME ?? c.volume ?? 0);
        return { time: rawDate, open: o, high: h, low: l, close: cl, volume: v };
      })
      .filter((r) => r.time.length === 10 && r.open > 0 && r.close > 0)
      .sort((a, b) => a.time.localeCompare(b.time));

    // Deduplicate timestamps (Lightweight Charts requires strictly ascending unique times)
    const dedup: typeof rows = [];
    const seen = new Set<string>();
    for (const r of rows) {
      if (!seen.has(r.time)) {
        seen.add(r.time);
        dedup.push(r);
      }
    }
    if (!dedup.length) return;

    this.chart = createChart(host, {
      width: host.clientWidth || 640,
      height: this.height,
      layout: {
        background: { type: ColorType.Solid, color: '#0b1120' },
        textColor: '#cbd5e1',
      },
      grid: {
        vertLines: { color: 'rgba(148,163,184,0.08)' },
        horzLines: { color: 'rgba(148,163,184,0.08)' },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: 'rgba(148,163,184,0.2)' },
      timeScale: { borderColor: 'rgba(148,163,184,0.2)', timeVisible: false },
    });

    const candleSeries = this.chart.addSeries(CandlestickSeries, {
      upColor: '#10b981',
      downColor: '#ef4444',
      borderVisible: false,
      wickUpColor: '#10b981',
      wickDownColor: '#ef4444',
    });
    candleSeries.setData(dedup.map((r) => ({ time: r.time, open: r.open, high: r.high, low: r.low, close: r.close })));

    // Volume histogram on separate bottom scale
    const volSeries = this.chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: '',
    });
    volSeries.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
    volSeries.setData(
      dedup.map((r) => ({
        time: r.time,
        value: r.volume,
        color: r.close >= r.open ? 'rgba(16,185,129,0.28)' : 'rgba(239,68,68,0.28)',
      }))
    );

    // SMA 20 & SMA 50 overlays
    const buildSma = (period: number) => {
      const pts: { time: string; value: number }[] = [];
      let sum = 0;
      for (let i = 0; i < dedup.length; i++) {
        sum += dedup[i].close;
        if (i >= period) sum -= dedup[i - period].close;
        if (i >= period - 1) {
          pts.push({ time: dedup[i].time, value: Number((sum / period).toFixed(2)) });
        }
      }
      return pts;
    };

    const sma20Data = buildSma(20);
    if (sma20Data.length) {
      const s20 = this.chart.addSeries(LineSeries, { color: '#38bdf8', lineWidth: 1, title: 'SMA 20' });
      s20.setData(sma20Data);
    }
    const sma50Data = buildSma(50);
    if (sma50Data.length) {
      const s50 = this.chart.addSeries(LineSeries, { color: '#f59e0b', lineWidth: 2, title: 'SMA 50' });
      s50.setData(sma50Data);
    }

    // Horizontal trade level lines (Target / Stop Loss / Entry)
    if (this.targetPrice && this.targetPrice > 0) {
      candleSeries.createPriceLine({
        price: this.targetPrice,
        color: '#10b981',
        lineWidth: 2,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: 'Target',
      });
    }
    if (this.stopLoss && this.stopLoss > 0) {
      candleSeries.createPriceLine({
        price: this.stopLoss,
        color: '#ef4444',
        lineWidth: 2,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: 'Stop Loss',
      });
    }
    if (this.entryPrice && this.entryPrice > 0) {
      candleSeries.createPriceLine({
        price: this.entryPrice,
        color: '#60a5fa',
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        axisLabelVisible: true,
        title: 'Entry',
      });
    }

    this.chart.timeScale().fitContent();
  }
}
