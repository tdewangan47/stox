import { test, expect, Page } from '@playwright/test';
import * as fs from 'fs';
import * as path from 'path';

const ROUTES: Array<{ path: string; name: string }> = [
  { path: '/watchlist', name: 'watchlist' },
  { path: '/command-center', name: 'command-center' },
  { path: '/analyze', name: 'analyze' },
  { path: '/screener', name: 'screener' },
  { path: '/sector-cycles', name: 'sector-cycles' },
  { path: '/sector', name: 'sector-research' },
  { path: '/catalysts', name: 'catalysts' },
  { path: '/history', name: 'history' },
  { path: '/journal', name: 'journal' },
  { path: '/swing5d', name: 'swing5d' },
  { path: '/table-triggers', name: 'table-triggers' },
  { path: '/table-btst-2pm', name: 'table-btst-2pm' },
  { path: '/table-quick-picks', name: 'table-quick-picks' },
  { path: '/table-pre-breakout', name: 'table-pre-breakout' },
  { path: '/table-fundamentals', name: 'table-fundamentals' },
  { path: '/stats', name: 'stats' },
  { path: '/manage-stocks', name: 'manage-stocks' },
  { path: '/tags', name: 'tags' },
];

const THEMES: Array<'dark' | 'light'> = ['dark', 'light'];

interface AuditIssue {
  kind: 'low-contrast' | 'dark-leak-in-light' | 'horizontal-overflow';
  selector: string;
  text?: string;
  fg?: string;
  bg?: string;
  ratio?: number;
  details?: string;
}

async function setTheme(page: Page, theme: 'dark' | 'light'): Promise<void> {
  await page.evaluate((t) => {
    localStorage.setItem('stox_theme', t);
    document.documentElement.setAttribute('data-theme', t);
  }, theme);
  await page.waitForTimeout(150);
}

async function runDomStyleAudit(page: Page, theme: 'dark' | 'light'): Promise<AuditIssue[]> {
  return page.evaluate((activeTheme) => {
    const issues: AuditIssue[] = [];

    // 1. Horizontal overflow check
    const docWidth = document.documentElement.scrollWidth;
    const winWidth = window.innerWidth;
    if (docWidth > winWidth + 4) {
      issues.push({
        kind: 'horizontal-overflow',
        selector: 'html',
        details: `scrollWidth=${docWidth} > innerWidth=${winWidth}`,
      });
    }

    function parseRgba(str: string): [number, number, number, number] | null {
      const m = str.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/);
      if (!m) return null;
      return [parseFloat(m[1]), parseFloat(m[2]), parseFloat(m[3]), m[4] !== undefined ? parseFloat(m[4]) : 1];
    }

    function composite(
      fg: [number, number, number, number],
      bg: [number, number, number]
    ): [number, number, number] {
      const a = fg[3];
      return [
        fg[0] * a + bg[0] * (1 - a),
        fg[1] * a + bg[1] * (1 - a),
        fg[2] * a + bg[2] * (1 - a),
      ];
    }

    function luminance([r, g, b]: [number, number, number]): number {
      const [rs, gs, bs] = [r, g, b].map((c) => {
        const s = c / 255;
        return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
      });
      return 0.2126 * rs + 0.7152 * gs + 0.0722 * bs;
    }

    function contrastRatio(c1: [number, number, number], c2: [number, number, number]): number {
      const l1 = luminance(c1);
      const l2 = luminance(c2);
      const lighter = Math.max(l1, l2);
      const darker = Math.min(l1, l2);
      return (lighter + 0.05) / (darker + 0.05);
    }

    function getEffectiveBg(el: Element): [number, number, number] {
      const layers: Array<[number, number, number, number]> = [];
      let cur: Element | null = el;
      while (cur && cur.nodeType === 1) {
        const st = getComputedStyle(cur);
        const parsed = parseRgba(st.backgroundColor);
        if (parsed && parsed[3] > 0.01) {
          layers.push(parsed);
          if (parsed[3] >= 0.99) break;
        } else if (st.backgroundImage && st.backgroundImage.includes('gradient')) {
          const gradColor = parseRgba(st.backgroundImage);
          if (gradColor && gradColor[3] > 0.5) {
            layers.push(gradColor);
            if (gradColor[3] >= 0.99) break;
          }
        }
        cur = cur.parentElement;
      }
      let base: [number, number, number] = activeTheme === 'light' ? [246, 245, 240] : [9, 13, 22];
      for (let i = layers.length - 1; i >= 0; i--) {
        base = composite(layers[i], base);
      }
      return base;
    }

    function describeEl(el: Element): string {
      const tag = el.tagName.toLowerCase();
      const cls = Array.from(el.classList).slice(0, 3).join('.');
      return cls ? `${tag}.${cls}` : tag;
    }

    function isVisible(el: Element): boolean {
      const rect = el.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return false;
      const st = getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) < 0.1) return false;
      return true;
    }

    const seenLowContrast = new Set<string>();
    const seenDarkLeak = new Set<string>();

    const allEls = document.querySelectorAll('body *');
    for (const el of Array.from(allEls)) {
      if (!isVisible(el)) continue;
      const st = getComputedStyle(el);
      const rect = el.getBoundingClientRect();

      // 2. Dark surface leak in light mode
      if (activeTheme === 'light' && rect.width >= 140 && rect.height >= 36) {
        const bgParsed = parseRgba(st.backgroundColor);
        if (bgParsed && bgParsed[3] >= 0.5) {
          const effBg = getEffectiveBg(el);
          const lum = luminance(effBg);
          // Exclude explicit accent buttons (e.g. primary blue/emerald buttons) by checking saturation
          const maxC = Math.max(effBg[0], effBg[1], effBg[2]);
          const minC = Math.min(effBg[0], effBg[1], effBg[2]);
          const isNeutralDark = lum < 0.08 && (maxC - minC) < 45;
          if (isNeutralDark) {
            const key = describeEl(el);
            if (!seenDarkLeak.has(key)) {
              seenDarkLeak.add(key);
              issues.push({
                kind: 'dark-leak-in-light',
                selector: key,
                bg: `rgb(${effBg.map((v) => Math.round(v)).join(',')})`,
                details: `${Math.round(rect.width)}x${Math.round(rect.height)}`,
              });
            }
          }
        }
      }

      // 3. Direct text contrast check
      let directText = '';
      for (const node of Array.from(el.childNodes)) {
        if (node.nodeType === Node.TEXT_NODE) {
          directText += node.textContent || '';
        }
      }
      directText = directText.trim();
      if (!directText || directText.length < 2) continue;
      // Ignore pure emoji/symbols
      if (!/[a-zA-Z0-9]/.test(directText)) continue;

      const fgParsed = parseRgba(st.color);
      if (!fgParsed) continue;
      const effBg = getEffectiveBg(el);
      const effFg = composite(fgParsed, effBg);
      const ratio = contrastRatio(effFg, effBg);

      if (ratio < 3.2) {
        const key = `${describeEl(el)}|${Math.round(effFg[0])},${Math.round(effFg[1])},${Math.round(effFg[2])}|${Math.round(effBg[0])},${Math.round(effBg[1])},${Math.round(effBg[2])}`;
        if (!seenLowContrast.has(key)) {
          seenLowContrast.add(key);
          issues.push({
            kind: 'low-contrast',
            selector: describeEl(el),
            text: directText.slice(0, 40),
            fg: `rgb(${effFg.map((v) => Math.round(v)).join(',')})`,
            bg: `rgb(${effBg.map((v) => Math.round(v)).join(',')})`,
            ratio: Math.round(ratio * 100) / 100,
          });
        }
      }
    }

    return issues;
  }, theme);
}

const reportDir = path.join(__dirname, 'audit-report');
const allFindings: Record<string, Record<string, AuditIssue[]>> = {};

test.describe('Full UI Style & Theme Audit', () => {
  test.afterAll(() => {
    fs.mkdirSync(reportDir, { recursive: true });
    fs.writeFileSync(
      path.join(reportDir, 'style-audit.json'),
      JSON.stringify(allFindings, null, 2),
      'utf-8'
    );
  });

  for (const route of ROUTES) {
    test(`Audit ${route.name} (${route.path}) in dark & light themes`, async ({ page }) => {
      const consoleErrors: string[] = [];
      page.on('pageerror', (err) => consoleErrors.push(err.message));

      allFindings[route.name] = {};

      await page.goto(route.path, { waitUntil: 'domcontentloaded' });
      await page.locator('app-header').waitFor({ state: 'visible', timeout: 15000 });
      await page.waitForTimeout(500);

      for (const theme of THEMES) {
        await setTheme(page, theme);
        await page.waitForTimeout(250);

        const issues = await runDomStyleAudit(page, theme);
        allFindings[route.name][theme] = issues;

        if (issues.length > 0) {
          fs.mkdirSync(path.join(reportDir, 'screenshots'), { recursive: true });
          await page.screenshot({
            path: path.join(reportDir, 'screenshots', `${route.name}-${theme}.png`),
            fullPage: false,
          });
        }
      }

      expect(consoleErrors, `Uncaught page errors on ${route.path}`).toEqual([]);
      const totalIssues =
        (allFindings[route.name]['dark']?.length ?? 0) +
        (allFindings[route.name]['light']?.length ?? 0);
      expect(
        totalIssues,
        `Style issues on ${route.name}:\n${JSON.stringify(allFindings[route.name], null, 2)}`
      ).toBe(0);
    });
  }
});
