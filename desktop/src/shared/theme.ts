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
