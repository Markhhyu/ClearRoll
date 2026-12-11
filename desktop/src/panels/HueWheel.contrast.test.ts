// The wheel's knob is a light core inside a dark outline. On its own the light
// core falls below 3:1 on the wheel's brightest wedges, so the outline is the
// boundary the eye (and this test) measures: WCAG contrast between `--knob` and
// `--wheel-knob-outline` must stay >= 3:1 in every theme. The second test also
// proves the two-tone knob is distinguishable from every one of the 36 wedges.
//
// The colours are read from `styles/theme.css`, so changing a theme token or a
// wedge fill is what moves the measurement — there is no second copy here.

// Vitest's CSS pipeline rewrites `.css` imports and `?raw` comes back empty,
// so this node-environment test reads the stylesheet from disk instead of
// keeping a second copy of the theme tokens.
/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { HUE_WEDGES } from './HueWheel';

const css = readFileSync(new URL('../styles/theme.css', import.meta.url), 'utf8');

const THEME_SELECTOR = {
  dark: ':root {',
  light: ":root[data-theme='light'] {",
  paper: ":root[data-theme='paper'] {",
} as const;

type ThemeName = keyof typeof THEME_SELECTOR;

function themeVars(theme: ThemeName): Record<string, string> {
  const start = css.indexOf(THEME_SELECTOR[theme]);
  if (start < 0) throw new Error(`theme.css has no ${theme} block`);
  const open = css.indexOf('{', start);
  const close = css.indexOf('\n}', open);
  if (open < 0 || close < 0) throw new Error(`theme.css ${theme} block is not closed`);
  const vars: Record<string, string> = {};
  for (const match of css.slice(open + 1, close).matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    vars[match[1]!] = match[2]!.trim();
  }
  return vars;
}

function rgb(value: string): [number, number, number] {
  const hex = /^#([0-9a-f]{6})$/i.exec(value.trim());
  if (hex) {
    const n = Number.parseInt(hex[1]!, 16);
    return [(n >> 16) & 0xff, (n >> 8) & 0xff, n & 0xff].map((c) => c / 255) as [number, number, number];
  }
  const hsl = /^hsl\(\s*([\d.]+)\s+([\d.]+)%\s+([\d.]+)%\s*\)$/.exec(value.trim());
  if (!hsl) throw new Error(`unsupported colour ${value}`);
  const h = Number(hsl[1]);
  const s = Number(hsl[2]) / 100;
  const l = Number(hsl[3]) / 100;
  const c = (1 - Math.abs(2 * l - 1)) * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = l - c / 2;
  const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x]
    : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
  return [r + m, g + m, b + m];
}

function luminance(value: string): number {
  const channel = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const [r, g, b] = rgb(value);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrast(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

describe('HueWheel contrast', () => {
  const themes = Object.keys(THEME_SELECTOR) as ThemeName[];

  it.each(themes)('keeps the knob core at 3:1 against its outline in the %s theme', (theme) => {
    const vars = themeVars(theme);
    expect(vars['--knob'], `${theme} --knob`).toMatch(/^#[0-9a-f]{6}$/i);
    expect(vars['--wheel-knob-outline'], `${theme} --wheel-knob-outline`).toMatch(/^#[0-9a-f]{6}$/i);
    expect(contrast(vars['--knob']!, vars['--wheel-knob-outline']!)).toBeGreaterThanOrEqual(3);
  });

  it.each(themes)('keeps the two-tone knob visible on every hue in the %s theme', (theme) => {
    const vars = themeVars(theme);
    for (const wedge of HUE_WEDGES) {
      // Either the dark outline or the light core itself must clear 3:1 against
      // the wedge; on the brightest green the core fails and the outline wins.
      expect(Math.max(
        contrast(wedge.fill, vars['--knob']!),
        contrast(wedge.fill, vars['--wheel-knob-outline']!),
      ), `${theme} ${wedge.fill}`).toBeGreaterThanOrEqual(3);
    }
  });
});
