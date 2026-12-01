import { describe, expect, it } from 'vitest';
import {
  buildInstantCaption,
  cardMargins,
  formatInstantDate,
  INSTANT_FRAME_PAPER,
  instantCardSize,
  instantFrameFamily,
  instantFrameRequest,
} from './instantFrame';

describe('instant print cards', () => {
  it('maps every instant stock, including the format aliases', () => {
    expect(instantFrameFamily('polaroid_600')).toBe('polaroid600');
    expect(instantFrameFamily('polaroid_sx70')).toBe('polaroid600');
    expect(instantFrameFamily('polaroid_itype')).toBe('polaroid600');
    expect(instantFrameFamily('polaroid_spectra')).toBe('polaroid_spectra');
    expect(instantFrameFamily('fujifilm_instax_mini')).toBe('instax_mini');
    expect(instantFrameFamily('fujifilm_instax_square')).toBe('instax_square');
    expect(instantFrameFamily('fujifilm_instax_wide')).toBe('instax_wide');
  });

  it('leaves ordinary films alone', () => {
    expect(instantFrameFamily('kodak_portra_400')).toBeNull();
    expect(instantFrameFamily(undefined)).toBeNull();
    expect(instantFrameRequest('kodak_portra_400', true)).toBeUndefined();
    expect(instantFrameRequest('polaroid_600', false)).toBeUndefined();
    expect(instantFrameRequest('polaroid_600', true)).toEqual({ family: 'polaroid600' });
  });

  it('reproduces the physical card proportions', () => {
    // 600: image 79 mm on an 88 x 107 mm card -> 4.5 mm sides/top, 23.5 mm foot.
    const square = instantCardSize(790, 790, 'polaroid600');
    expect(square.side).toBe(45);
    expect(square.top).toBe(45);
    expect(square.bottom).toBe(235);
    expect(square.width).toBe(880);
    expect(square.height).toBe(1070);

    // Instax mini: image 62 x 46 on an 86 x 54 card -> 12 mm sides, 4 mm top/bottom.
    const mini = instantCardSize(620, 460, 'instax_mini');
    expect(mini.side).toBe(120);
    expect(mini.top).toBe(40);
    expect(mini.bottom).toBe(40);
    expect(mini.width).toBe(860);
    expect(mini.height).toBe(540);
  });

  it('uses the image short side, so a landscape keeps the border weight', () => {
    const a = instantCardSize(1000, 1000, 'polaroid600');
    const b = instantCardSize(1500, 1000, 'polaroid600');
    expect(b.side).toBe(a.side);
    expect(b.bottom).toBe(a.bottom);
    expect(b.width).toBe(1500 + 2 * a.side);
  });

  it('gives the canvas unrounded margins and the paper colour', () => {
    const m = cardMargins(790, 790, 'polaroid600');
    expect(m.left).toBeCloseTo((4.5 / 79) * 790, 6);
    expect(m.bottom).toBeCloseTo((23.5 / 79) * 790, 6);
    expect(INSTANT_FRAME_PAPER.polaroid600).toBe('rgb(247, 243, 235)');
    expect(INSTANT_FRAME_PAPER.instax_wide).toBe('rgb(250, 250, 249)');
  });

  it('writes the date, film and exposure on the card foot', () => {
    expect(formatInstantDate('2026:11:30 12:34:56')).toBe('2026 11 30');
    expect(formatInstantDate('2026-11-30T12:34:56')).toBe('2026 11 30');
    expect(buildInstantCaption({
      date: '2026:11:30 12:34:56',
      film: 'Polaroid 600 (estimated)',
      shutterS: 1 / 125,
      aperture: 2.8,
      iso: 400,
    })).toBe('2026 11 30\nPolaroid 600  1/125  f/2.8  ISO 400');
  });

  it('uses a custom line, in printable ASCII only, and keeps it out of the request otherwise', () => {
    expect(buildInstantCaption({ custom: '  hello\nworld  ' })).toBe('hello world');
    expect(buildInstantCaption({ custom: '拍立得' })).toBe('');
    expect(instantFrameRequest('polaroid_600', true, '2026 11 30')).toEqual({
      family: 'polaroid600', caption: '2026 11 30',
    });
    expect(instantFrameRequest('polaroid_600', true, '', { development: 0.4, gloss: 0.3 })).toEqual({
      family: 'polaroid600', development: 0.4, gloss: 0.3,
    });
    // Finished and unglossed is the plain card, not two no-op keys.
    expect(instantFrameRequest('polaroid_600', true, '', { development: 1, gloss: 0 })).toEqual({
      family: 'polaroid600',
    });
  });
});
