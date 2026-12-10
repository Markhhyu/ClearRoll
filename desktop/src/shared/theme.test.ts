import { describe, expect, it } from 'vitest';
import {
  CANVAS_SURROUND_LIST,
  DEFAULT_CANVAS_SURROUND,
  isCanvasSurround,
  resolveCanvasSurround,
  resolveCanvasSurroundCss,
  themeSurround,
} from './theme';

describe('canvas surround theme locking', () => {
  it('defaults to dark neutral gray and recognises all valid surround modes', () => {
    expect(DEFAULT_CANVAS_SURROUND).toBe('dark-gray');
    expect(CANVAS_SURROUND_LIST.map((item) => item.id).sort()).toEqual([
      'black',
      'dark-gray',
      'follow',
      'mid-gray',
      'white',
    ]);
    expect(isCanvasSurround('dark-gray')).toBe(true);
    expect(isCanvasSurround('mid-gray')).toBe(true);
    expect(isCanvasSurround('follow')).toBe(true);
    expect(isCanvasSurround('neon')).toBe(false);
  });

  it('keeps locked neutral surround identical across light, paper, and dark themes', () => {
    for (const mode of ['black', 'dark-gray', 'mid-gray', 'white'] as const) {
      const light = resolveCanvasSurround('light', mode);
      const paper = resolveCanvasSurround('paper', mode);
      const dark = resolveCanvasSurround('dark', mode);
      expect(light).toBe(paper);
      expect(paper).toBe(dark);

      const lightCss = resolveCanvasSurroundCss('light', mode);
      const paperCss = resolveCanvasSurroundCss('paper', mode);
      const darkCss = resolveCanvasSurroundCss('dark', mode);
      expect(lightCss).toBe(paperCss);
      expect(paperCss).toBe(darkCss);
    }
  });

  it('tracks the active UI theme surround when mode is follow', () => {
    for (const theme of ['light', 'paper', 'dark'] as const) {
      expect(resolveCanvasSurround(theme, 'follow')).toBe(themeSurround(theme));
    }
  });
});
