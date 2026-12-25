/**
 * StockEdge-style Mini SVG Chart Pattern Glyph.
 * Renders a crisp, immediately recognizable geometric SVG icon for technical chart patterns
 * (Channels, Wedges, Triangles, Double Bottom/Top, H&S, Cup & Handle, VCP, Flags, etc.).
 */

import { Component, Input, ChangeDetectionStrategy } from '@angular/core';
import { CommonModule } from '@angular/common';

export type PatternGlyphType =
  | 'falling-channel'
  | 'rising-channel'
  | 'flat-channel'
  | 'falling-wedge'
  | 'rising-wedge'
  | 'symmetrical-triangle'
  | 'ascending-triangle'
  | 'descending-triangle'
  | 'double-bottom'
  | 'double-top'
  | 'head-and-shoulders'
  | 'inverse-head-and-shoulders'
  | 'cup-and-handle'
  | 'saucer'
  | 'vcp'
  | 'bull-flag'
  | 'bear-flag'
  | 'squeeze'
  | 'harmonic'
  | 'ma-cross-bull'
  | 'ma-cross-bear'
  | 'candle-bull'
  | 'candle-bear'
  | 'generic-bull'
  | 'generic-bear'
  | 'generic-neutral';

@Component({
  selector: 'app-pattern-glyph',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="pattern-glyph-wrap" [title]="pattern">
      <svg
        class="pattern-glyph-svg"
        [attr.width]="width"
        [attr.height]="height"
        viewBox="0 0 48 34"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        @switch (glyphType) {
          <!-- Falling Channel (soft purple) -->
          @case ('falling-channel') {
            <polygon points="4,4 44,18 44,30 4,16" fill="rgba(167, 139, 250, 0.35)" />
            <line x1="4" y1="4" x2="44" y2="18" stroke="#a78bfa" stroke-width="1.6" />
            <line x1="4" y1="16" x2="44" y2="30" stroke="#a78bfa" stroke-width="1.6" />
          }

          <!-- Rising Channel (soft purple) -->
          @case ('rising-channel') {
            <polygon points="4,16 44,4 44,18 4,30" fill="rgba(167, 139, 250, 0.35)" />
            <line x1="4" y1="16" x2="44" y2="4" stroke="#a78bfa" stroke-width="1.6" />
            <line x1="4" y1="30" x2="44" y2="18" stroke="#a78bfa" stroke-width="1.6" />
          }

          <!-- Flat Channel / Darvas Box / Rectangle (soft purple) -->
          @case ('flat-channel') {
            <rect x="4" y="7" width="40" height="20" fill="rgba(167, 139, 250, 0.32)" />
            <line x1="4" y1="7" x2="44" y2="7" stroke="#a78bfa" stroke-width="1.6" />
            <line x1="4" y1="27" x2="44" y2="27" stroke="#a78bfa" stroke-width="1.6" />
          }

          <!-- Falling Wedge (bullish green converging) -->
          @case ('falling-wedge') {
            <polygon points="4,4 44,24 44,29 4,21" fill="rgba(52, 211, 153, 0.35)" />
            <line x1="4" y1="4" x2="44" y2="24" stroke="#10b981" stroke-width="1.6" />
            <line x1="4" y1="21" x2="44" y2="29" stroke="#10b981" stroke-width="1.6" />
          }

          <!-- Rising Wedge (bearish red converging) -->
          @case ('rising-wedge') {
            <polygon points="4,10 44,4 44,8 4,30" fill="rgba(248, 113, 113, 0.38)" />
            <line x1="4" y1="10" x2="44" y2="4" stroke="#ef4444" stroke-width="1.6" />
            <line x1="4" y1="30" x2="44" y2="8" stroke="#ef4444" stroke-width="1.6" />
          }

          <!-- Symmetrical Triangle (soft purple converging) -->
          @case ('symmetrical-triangle') {
            <polygon points="4,4 44,15 44,19 4,30" fill="rgba(167, 139, 250, 0.35)" />
            <line x1="4" y1="4" x2="44" y2="15" stroke="#a78bfa" stroke-width="1.6" />
            <line x1="4" y1="30" x2="44" y2="19" stroke="#a78bfa" stroke-width="1.6" />
          }

          <!-- Ascending Triangle (bullish green flat top, rising bottom) -->
          @case ('ascending-triangle') {
            <polygon points="4,7 44,7 44,12 4,29" fill="rgba(52, 211, 153, 0.32)" />
            <line x1="4" y1="7" x2="44" y2="7" stroke="#10b981" stroke-width="1.6" />
            <line x1="4" y1="29" x2="44" y2="12" stroke="#10b981" stroke-width="1.6" />
          }

          <!-- Descending Triangle (bearish red falling top, flat bottom) -->
          @case ('descending-triangle') {
            <polygon points="4,5 44,22 44,27 4,27" fill="rgba(248, 113, 113, 0.35)" />
            <line x1="4" y1="5" x2="44" y2="22" stroke="#ef4444" stroke-width="1.6" />
            <line x1="4" y1="27" x2="44" y2="27" stroke="#ef4444" stroke-width="1.6" />
          }

          <!-- Double Bottom (crisp green W + support line) -->
          @case ('double-bottom') {
            <polyline points="4,6 16,28 24,16 33,28 44,8" stroke="#10b981" stroke-width="1.8" stroke-linejoin="round" />
            <line x1="12" y1="28" x2="38" y2="28" stroke="#10b981" stroke-width="1.2" stroke-dasharray="2 2" />
          }

          <!-- Double Top (crisp red M + resistance line) -->
          @case ('double-top') {
            <polyline points="4,28 16,6 24,18 33,6 44,26" stroke="#ef4444" stroke-width="1.8" stroke-linejoin="round" />
            <line x1="12" y1="6" x2="38" y2="6" stroke="#ef4444" stroke-width="1.2" stroke-dasharray="2 2" />
          }

          <!-- Head & Shoulders (bearish red) -->
          @case ('head-and-shoulders') {
            <polyline points="3,26 11,14 17,24 24,5 31,24 37,14 45,28" stroke="#ef4444" stroke-width="1.7" stroke-linejoin="round" />
            <line x1="8" y1="24" x2="40" y2="24" stroke="#f87171" stroke-width="1.1" stroke-dasharray="3 2" />
          }

          <!-- Inverse Head & Shoulders (bullish green) -->
          @case ('inverse-head-and-shoulders') {
            <polyline points="3,8 11,20 17,10 24,29 31,10 37,20 45,6" stroke="#10b981" stroke-width="1.7" stroke-linejoin="round" />
            <line x1="8" y1="10" x2="40" y2="10" stroke="#34d399" stroke-width="1.1" stroke-dasharray="3 2" />
          }

          <!-- Cup & Handle (bullish green) -->
          @case ('cup-and-handle') {
            <path d="M 4 9 C 8 30, 26 30, 31 10 C 34 16, 39 16, 44 6" stroke="#10b981" stroke-width="1.8" />
            <line x1="4" y1="9" x2="42" y2="9" stroke="#34d399" stroke-width="1.1" stroke-dasharray="3 2" />
          }

          <!-- Saucer / Rounding Bottom (bullish green) -->
          @case ('saucer') {
            <path d="M 4 8 Q 24 34 44 8" stroke="#10b981" stroke-width="1.9" />
            <line x1="4" y1="8" x2="44" y2="8" stroke="#34d399" stroke-width="1.1" stroke-dasharray="3 2" />
          }

          <!-- VCP Volatility Contraction Coil (bullish green) -->
          @case ('vcp') {
            <polyline points="3,10 10,28 17,11 23,23 29,12 34,18 39,12 45,6" stroke="#10b981" stroke-width="1.7" stroke-linejoin="round" />
            <line x1="3" y1="10" x2="41" y2="10" stroke="#34d399" stroke-width="1.1" stroke-dasharray="2 2" />
          }

          <!-- Bull Flag -->
          @case ('bull-flag') {
            <line x1="8" y1="30" x2="18" y2="7" stroke="#10b981" stroke-width="2" />
            <polygon points="18,7 42,13 42,22 18,16" fill="rgba(52, 211, 153, 0.32)" stroke="#10b981" stroke-width="1.3" />
          }

          <!-- Bear Flag -->
          @case ('bear-flag') {
            <line x1="8" y1="4" x2="18" y2="27" stroke="#ef4444" stroke-width="2" />
            <polygon points="18,18 42,12 42,21 18,27" fill="rgba(248, 113, 113, 0.35)" stroke="#ef4444" stroke-width="1.3" />
          }

          <!-- TTM Bollinger Squeeze -->
          @case ('squeeze') {
            <path d="M 3 5 Q 24 14 45 14" stroke="#38bdf8" stroke-width="1.5" />
            <path d="M 3 29 Q 24 20 45 20" stroke="#38bdf8" stroke-width="1.5" />
            <circle cx="24" cy="17" r="2.2" fill="#f59e0b" />
            <circle cx="33" cy="17" r="2.2" fill="#10b981" />
            <circle cx="42" cy="17" r="2.2" fill="#10b981" />
          }

          <!-- Harmonic (Gartley / Bat) -->
          @case ('harmonic') {
            <polygon points="4,26 16,8 25,20" fill="rgba(56, 189, 248, 0.25)" />
            <polygon points="25,20 35,10 44,24" fill="rgba(167, 139, 250, 0.28)" />
            <polyline points="4,26 16,8 25,20 35,10 44,24" stroke="#38bdf8" stroke-width="1.5" stroke-linejoin="round" />
          }

          <!-- MA Cross Bullish / Golden Cross -->
          @case ('ma-cross-bull') {
            <path d="M 4 26 Q 24 22 44 10" stroke="#94a3b8" stroke-width="1.4" />
            <path d="M 4 30 Q 22 18 44 5" stroke="#10b981" stroke-width="1.8" />
          }

          <!-- MA Cross Bearish / Death Cross -->
          @case ('ma-cross-bear') {
            <path d="M 4 8 Q 24 12 44 24" stroke="#94a3b8" stroke-width="1.4" />
            <path d="M 4 4 Q 22 16 44 29" stroke="#ef4444" stroke-width="1.8" />
          }

          <!-- Bullish Candlestick -->
          @case ('candle-bull') {
            <line x1="14" y1="6" x2="14" y2="26" stroke="#ef4444" stroke-width="1.4" />
            <rect x="10" y="10" width="8" height="11" fill="#ef4444" rx="1" />
            <line x1="32" y1="4" x2="32" y2="29" stroke="#10b981" stroke-width="1.4" />
            <rect x="27" y="7" width="10" height="17" fill="#10b981" rx="1" />
          }

          <!-- Bearish Candlestick -->
          @case ('candle-bear') {
            <line x1="14" y1="6" x2="14" y2="26" stroke="#10b981" stroke-width="1.4" />
            <rect x="10" y="11" width="8" height="11" fill="#10b981" rx="1" />
            <line x1="32" y1="4" x2="32" y2="29" stroke="#ef4444" stroke-width="1.4" />
            <rect x="27" y="7" width="10" height="17" fill="#ef4444" rx="1" />
          }

          <!-- Generic Bullish -->
          @case ('generic-bull') {
            <polyline points="4,27 16,20 25,23 44,6" stroke="#10b981" stroke-width="1.8" stroke-linejoin="round" />
          }

          <!-- Generic Bearish -->
          @case ('generic-bear') {
            <polyline points="4,7 16,14 25,11 44,28" stroke="#ef4444" stroke-width="1.8" stroke-linejoin="round" />
          }

          <!-- Generic Neutral -->
          @default {
            <polyline points="4,18 16,12 28,22 44,16" stroke="#a78bfa" stroke-width="1.7" stroke-linejoin="round" />
          }
        }
      </svg>
    </span>
  `,
  styles: [`
    .pattern-glyph-wrap {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      border-radius: 6px;
      padding: 2px 4px;
      background: rgba(255, 255, 255, 0.03);
      border: 1px solid rgba(255, 255, 255, 0.06);
    }
    .pattern-glyph-svg {
      display: block;
    }
  `]
})
export class PatternGlyphComponent {
  @Input() pattern = '';
  @Input() direction = '';
  @Input() width = 44;
  @Input() height = 30;

  get glyphType(): PatternGlyphType {
    const p = (this.pattern || '').toLowerCase();
    const d = (this.direction || '').toLowerCase();

    if (p.includes('falling channel')) return 'falling-channel';
    if (p.includes('rising channel')) return 'rising-channel';
    if (p.includes('flat channel') || p.includes('darvas') || p.includes('rectangle') || p.includes('box')) return 'flat-channel';
    if (p.includes('falling wedge')) return 'falling-wedge';
    if (p.includes('rising wedge')) return 'rising-wedge';
    if (p.includes('symmetrical triangle')) return 'symmetrical-triangle';
    if (p.includes('ascending triangle')) return 'ascending-triangle';
    if (p.includes('descending triangle')) return 'descending-triangle';
    if (p.includes('double bottom')) return 'double-bottom';
    if (p.includes('double top')) return 'double-top';
    if (p.includes('inverse head') || p.includes('inv h&s') || p.includes('inverse h&s')) return 'inverse-head-and-shoulders';
    if (p.includes('head and shoulders') || p.includes('h&s')) return 'head-and-shoulders';
    if (p.includes('cup')) return 'cup-and-handle';
    if (p.includes('saucer') || p.includes('rounding bottom')) return 'saucer';
    if (p.includes('vcp') || p.includes('volatility contraction')) return 'vcp';
    if (p.includes('bull flag') || p.includes('bullish flag')) return 'bull-flag';
    if (p.includes('bear flag') || p.includes('bearish flag')) return 'bear-flag';
    if (p.includes('squeeze')) return 'squeeze';
    if (p.includes('gartley') || p.includes('bat') || p.includes('harmonic')) return 'harmonic';
    if (p.includes('golden cross') || (p.includes('ma crossover') && p.includes('bull'))) return 'ma-cross-bull';
    if (p.includes('death cross') || (p.includes('ma crossover') && p.includes('bear'))) return 'ma-cross-bear';
    if (p.includes('morning star') || (p.includes('engulfing') && p.includes('bull'))) return 'candle-bull';
    if (p.includes('evening star') || (p.includes('engulfing') && p.includes('bear'))) return 'candle-bear';

    if (d.includes('bull') || p.includes('bull') || p.includes('spring')) return 'generic-bull';
    if (d.includes('bear') || p.includes('bear') || p.includes('utad')) return 'generic-bear';
    return 'generic-neutral';
  }
}
