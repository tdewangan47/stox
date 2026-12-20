---
name: stox-design-system
description: Color palette, dark/light theme tokens, typography, and lightweight stateless UI display primitives (`frontend/src/app/shared/ui/`) for the Stox Angular application. Use whenever creating or updating UI screens, cards, badges, pills, metric chips, banners, or status states.
---

# Stox Color & Design System

## 1. Core Principles
- **Stateless UI Primitives**: All reusable display items live in `frontend/src/app/shared/ui/` as standalone, `ChangeDetectionStrategy.OnPush`, style-only Angular components with **zero internal state** (inputs + content projection only).
- **Soothing, Low-Glare Palette**: Avoid harsh neon accents or jarring high-contrast fills. Use desaturated, calm semantic tones (`--tone-*` CSS custom properties in `frontend/src/styles.css`) that remain comfortably legible (WCAG AA) in both **Dark** (`:root`) and **Light** (`[data-theme='light']`) themes.
- **No Stretched Capsules**: Symbol pills, badges, and metric chips always use `display: inline-flex; width: fit-content; align-self: flex-start; white-space: nowrap;`.
- **Unified Geometry**: All metric chips (`entry`, `trigger`, `stop-loss`, `upside`, `R:R`, `score`) share `border-radius: 6px`, `padding: 2px 7px`, `font-size: 0.72rem`, and `JetBrains Mono` tabular numerals.

## 2. Semantic Color Tokens (`--tone-<name>-fg/bg/border`)

| Semantic Tone | Dark Theme (fg / bg / border) | Light Theme (fg / bg / border) |
|---|---|---|
| `neutral` | `#aeb8c6` / `rgba(148,163,184,0.08)` / `rgba(148,163,184,0.16)` | `#475569` / `#e9eef5` / `rgba(71,85,105,0.16)` |
| `info` | `#7cb9dc` / `rgba(124,185,220,0.09)` / `rgba(124,185,220,0.20)` | `#2b6b8f` / `#e6f0f7` / `rgba(43,107,143,0.20)` |
| `success` | `#6ec4a7` / `rgba(110,196,167,0.09)` / `rgba(110,196,167,0.20)` | `#2b6e58` / `#e7f3ee` / `rgba(43,110,88,0.20)` |
| `warning` | `#d9b574` / `rgba(217,181,116,0.10)` / `rgba(217,181,116,0.22)` | `#855d24` / `#f6efe2` / `rgba(133,93,36,0.20)` |
| `danger` | `#d98a8c` / `rgba(217,138,140,0.09)` / `rgba(217,138,140,0.20)` | `#944447` / `#f6e9ea` / `rgba(148,68,71,0.20)` |
| `purple` | `#b39ddb` / `rgba(179,157,219,0.09)` / `rgba(179,157,219,0.20)` | `#624b8a` / `#efeaf6` / `rgba(98,75,138,0.20)` |

## 3. Stateless UI Primitives (`frontend/src/app/shared/ui/`)

Import from `../../shared/ui` (or `STOX_UI_COMPONENTS`):

1. **`<stox-badge>`** — Verdicts, stages, categories, tiers, RRG quadrants, counts.
   - Inputs: `tone: StoxTone = 'neutral'`, `size: 'sm' | 'md' = 'sm'`, `mono = false`, `pill = false`.
2. **`<stox-symbol-pill>`** — Stock ticker capsule (`CHEMPLASTS ↗`).
   - Inputs: `symbol: string`, `tone: 'info' | 'success' = 'info'`, `showArrow = false`, `clickable = true`.
3. **`<stox-metric-chip>`** — Numeric values (Entry, Stop Loss, Upside %, R:R, Score).
   - Inputs: `tone: StoxTone = 'info'`.
4. **`<stox-banner>`** — Page header banner with optional `[actions]` and `[meta]` slots.
   - Inputs: `heading: string`, `subtitle?: string`, `tone: 'info' | 'emerald' = 'info'`.
5. **`<stox-status-box>`** — Loading, empty, or error state box.
   - Inputs: `tone: 'loading' | 'empty' | 'error' = 'empty'`.
6. **`<stox-card>`** — Standard surface card with optional `title`, `wide`, and `[card-actions]` slot.
   - Inputs: `title?: string`, `wide = false`.

## 4. Verification
After any UI/style change, run:
- `npm --prefix frontend run build`
- `npx --prefix frontend playwright test --config frontend/playwright.config.ts`
