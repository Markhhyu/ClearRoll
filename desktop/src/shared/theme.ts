// theme.ts — shared theme catalogue, surround luminance and colour-scheme mapping.
// Pure layer: no React, DOM, state or platform imports.

export type ThemeId = 'light' | 'paper' | 'dark';

export interface ThemeMeta {
  id: ThemeId;
  en: string;
  zh: string;
  colorScheme: 'light' | 'dark';
  /** Canvas surround channel (0..1, matching `--ground`) for WebGL / WebGPU clears. */
  surround: number;
  /** Preview swatch pair shown in the theme switcher. */
  swatch: string;
  accent: string;
}

export const THEMES: Record<ThemeId, ThemeMeta> = {
  light: {
    id: 'light',
    en: 'Clean Light',
    zh: '清爽浅色',
    colorScheme: 'light',
    surround: 0xe9 / 255,
    swatch: '#f7f8fa',
    accent: '#2c6be8',
  },
  paper: {
    id: 'paper',
    en: 'Warm Paper',
    zh: '暖纸柔光',
    colorScheme: 'light',
    surround: 0xe6 / 255,
    swatch: '#f6f4ef',
    accent: '#357666',
  },
  dark: {
    id: 'dark',
    en: 'Darkroom',
    zh: '暗室深色',
    colorScheme: 'dark',
    surround: 0x17 / 255,
    swatch: '#202124',
    accent: '#e3a961',
  },
};

export const THEME_LIST: readonly ThemeMeta[] = [THEMES.light, THEMES.paper, THEMES.dark];

export const DEFAULT_THEME: ThemeId = 'light';

export function isThemeId(value: unknown): value is ThemeId {
  return value === 'light' || value === 'paper' || value === 'dark';
}

export function themeColorScheme(theme: ThemeId): 'light' | 'dark' {
  return THEMES[theme].colorScheme;
}

export function themeSurround(theme: ThemeId): number {
  return THEMES[theme].surround;
}

export type CanvasSurround = 'follow' | 'black' | 'dark-gray' | 'mid-gray' | 'white';

export interface CanvasSurroundMeta {
  id: CanvasSurround;
  en: string;
  zh: string;
  /** Fixed sRGB channel (0..1) for WebGL/WebGPU clears; null tracks the UI theme. */
  luminance: number | null;
  /** Fixed CSS colour matching luminance; null tracks `--ground`. */
  css: string | null;
  /** Preview swatch fill shown in menus. */
  swatch: string;
}

export const CANVAS_SURROUNDS: Record<CanvasSurround, CanvasSurroundMeta> = {
  follow: {
    id: 'follow',
    en: 'Follow Theme',
    zh: '跟随主题',
    luminance: null,
    css: null,
    swatch: 'linear-gradient(135deg, #e9e9e9 50%, #171717 50%)',
  },
  black: {
    id: 'black',
    en: 'Black',
    zh: '纯黑',
    luminance: 0x0d / 255,
    css: '#0d0d0d',
    swatch: '#0d0d0d',
  },
  'dark-gray': {
    id: 'dark-gray',
    en: 'Dark Neutral Gray',
    zh: '暗中性灰',
    luminance: 0x26 / 255,
    css: '#262626',
    swatch: '#262626',
  },
  'mid-gray': {
    id: 'mid-gray',
    en: 'Mid Neutral Gray (18%)',
    zh: '18% 中性灰',
    luminance: 0x76 / 255,
    css: '#767676',
    swatch: '#767676',
  },
  white: {
    id: 'white',
    en: 'Gallery White',
    zh: '画廊浅灰白',
    luminance: 0xf0 / 255,
    css: '#f0f0f0',
    swatch: '#f0f0f0',
  },
};

export const CANVAS_SURROUND_LIST: readonly CanvasSurroundMeta[] = [
  CANVAS_SURROUNDS['dark-gray'],
  CANVAS_SURROUNDS['mid-gray'],
  CANVAS_SURROUNDS.black,
  CANVAS_SURROUNDS.white,
  CANVAS_SURROUNDS.follow,
];

export const DEFAULT_CANVAS_SURROUND: CanvasSurround = 'dark-gray';

export function isCanvasSurround(value: unknown): value is CanvasSurround {
  return value === 'follow' || value === 'black' || value === 'dark-gray' || value === 'mid-gray' || value === 'white';
}

export function resolveCanvasSurround(theme: ThemeId, surround: CanvasSurround): number {
  return CANVAS_SURROUNDS[surround].luminance ?? THEMES[theme].surround;
}

export function resolveCanvasSurroundCss(theme: ThemeId, surround: CanvasSurround): string {
  const fixed = CANVAS_SURROUNDS[surround].css;
  if (fixed) return fixed;
  const byte = Math.round(THEMES[theme].surround * 255).toString(16).padStart(2, '0');
  return `#${byte}${byte}${byte}`;
}
