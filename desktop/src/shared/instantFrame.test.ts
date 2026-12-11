import zh from '../../../assets/i18n/zh-Hans.json';
import { describe, expect, it } from 'vitest';
import {
  buildInstantCaption,
  cardMargins,
  DEFAULT_INSTANT_PAPER,
  formatInstantDate,
  INSTANT_DATE_STYLES,
  INSTANT_FRAME_PAPER,
  INSTANT_PAPER_STYLES,
  instantCardSize,
  instantFrameFamily,
  instantFrameRequest,
  instantMtfSigmaPx,
  instantTargetRatio,
  instantCaptionBytes,
  instantCaptionFontCss,
  instantPaperBase,
  instantPaperInk,
  instantPaperPaint,
  instantPaperStyle,
  registerPackPaperStyles,
} from './instantFrame';

describe('instant print cards', () => {
  it('registers a pack paper style and sends its numbers to the host', () => {
    registerPackPaperStyles([{
      id: 'pack-paper', name: { en: 'Pack paper', zh: '包相纸' }, group: 'classic',
      base: [240, 230, 220], accent: [230, 220, 210], ink: [70, 60, 50],
      pattern: 'solid', frequency: 0, duty: 0, pack: { id: 'org.example.papers', version: '1.0.0' },
    }]);
    expect(instantPaperStyle('pack-paper').name).toEqual({ en: 'Pack paper', zh: '包相纸' });
    const request = instantFrameRequest('polaroid_600', true, undefined, { paper: 'pack-paper' });
    expect(request).not.toHaveProperty('paper');
    expect(request?.paper_style).toMatchObject({ base: [240, 230, 220], pattern: 'solid' });
    registerPackPaperStyles([]);
  });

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

  it('rotates the card margins for a portrait image', () => {
    const portrait = instantCardSize(460, 620, 'instax_mini');
    expect(portrait).toEqual({ width: 540, height: 860, side: 40, top: 120, bottom: 120 });
    const margins = cardMargins(460, 620, 'instax_mini');
    expect(margins.left).toBeCloseTo(40, 4);
    expect(margins.top).toBeCloseTo(120, 4);
    // Spectra's card is square, but its window margins swap too.
    expect(instantCardSize(730, 920, 'polaroid_spectra')).toEqual({ width: 1020, height: 1020, side: 145, top: 50, bottom: 50 });
    // 600 is square, so orientation cannot change it.
    expect(instantCardSize(620, 620, 'polaroid600')).toEqual({ width: 690, height: 839, side: 35, top: 35, bottom: 184 });
  });

  it('names the image ratio each card needs', () => {
    expect(instantTargetRatio('polaroid600', 1500, 1000)).toBe(1);
    expect(instantTargetRatio('instax_mini', 1500, 1000)).toBeCloseTo(62 / 46, 6);
    expect(instantTargetRatio('instax_mini', 1000, 1500)).toBeCloseTo(46 / 62, 6);
    expect(instantTargetRatio('instax_wide', 1500, 1000)).toBeCloseTo(99 / 62, 6);
    expect(instantTargetRatio('polaroid_spectra', 730, 920)).toBeCloseTo(73 / 92, 6);
  });

  it('sizes the print MTF for 50 % contrast at 8 lp/mm', () => {
    // 790 px across 79 mm; 8 line pairs/mm is 0.8 cycles/px.
    expect(instantMtfSigmaPx('polaroid600', 790, 790)).toBeCloseTo(0.2343, 3);
    expect(instantMtfSigmaPx('polaroid600', 1580, 1580)).toBeCloseTo(0.4686, 3);
    expect(instantMtfSigmaPx('instax_mini', 620, 460)).toBeCloseTo(0.2343, 3);
  });

  it('gives the canvas unrounded margins and the paper colour', () => {
    const m = cardMargins(790, 790, 'polaroid600');
    expect(m.left).toBeCloseTo((4.5 / 79) * 790, 6);
    expect(m.bottom).toBeCloseTo((23.5 / 79) * 790, 6);
    expect(INSTANT_FRAME_PAPER.polaroid600).toBe('rgb(247, 243, 235)');
    expect(INSTANT_FRAME_PAPER.instax_wide).toBe('rgb(250, 250, 249)');
  });

  it('offers a rich border table whose default is the stock paper', () => {
    expect(DEFAULT_INSTANT_PAPER).toBe('auto');
    expect(INSTANT_PAPER_STYLES.length).toBeGreaterThanOrEqual(24);
    expect(new Set(INSTANT_PAPER_STYLES.map((style) => style.id)).size).toBe(INSTANT_PAPER_STYLES.length);
    expect(instantPaperStyle('nope').id).toBe('auto');
    const obsidianName = instantPaperStyle('black').name;
    expect(typeof obsidianName === 'string' && zh[obsidianName]).toBe('曜石黑');
    expect(instantPaperBase(instantPaperStyle('auto'), 'instax_mini')).toEqual([250, 250, 249]);
    expect(instantPaperBase(instantPaperStyle('auto'), 'polaroid600')).toEqual([247, 243, 235]);
    expect(instantPaperInk(instantPaperStyle('auto'), 'instax_mini')).toEqual([74, 68, 58]);
    expect(instantPaperInk(instantPaperStyle('black'), 'polaroid600')).toEqual([214, 210, 202]);
  });

  it('paints the same border the host composes', () => {
    const card = { width: 880, height: 1070, offsetX: 45, offsetY: 45 };
    const classic = instantPaperPaint(instantPaperStyle('classic'), 'polaroid600', card);
    expect(classic.backgroundColor).toBe('rgb(247, 243, 235)');
    expect(classic.backgroundImage).toContain('radial-gradient');

    const stripes = instantPaperPaint(instantPaperStyle('candy'), 'polaroid600', card);
    expect(stripes.backgroundImage).toContain('repeating-linear-gradient');
    expect(stripes.backgroundSize).toContain('880px 1070px');
    expect(stripes.backgroundPosition).toContain('-45px -45px');

    const dots = instantPaperPaint(instantPaperStyle('polka'), 'polaroid600', card);
    expect(dots.backgroundImage).toContain('radial-gradient');
    expect(dots.backgroundRepeat).toBe('no-repeat, repeat');

    const gradient = instantPaperPaint(instantPaperStyle('gold'), 'polaroid600', card);
    expect(gradient.backgroundImage).toContain('linear-gradient');
  });

  it('writes the date, film and exposure on the card foot', () => {
    expect(formatInstantDate('2026:11:30 12:34:56')).toBe('2026 11 30');
    expect(formatInstantDate('2026-11-30T12:34:56')).toBe('2026 11 30');
    expect(formatInstantDate('2026:11:30 12:34:56', 'dash')).toBe('2026-11-30');
    expect(formatInstantDate('2026:11:30 12:34:56', 'dot')).toBe('2026.11.30');
    expect(buildInstantCaption({
      date: '2026:11:30 12:34:56',
      film: 'Polaroid 600 (estimated)',
      shutterS: 1 / 125,
      aperture: 2.8,
      iso: 400,
    })).toBe('2026 11 30\nPolaroid 600 1/125 f/2.8 ISO 400');
    // The catalogue's parenthetical is not something a photographer writes.
    expect(buildInstantCaption({ film: 'Fujifilm Instax WIDE (mini emulsion)' })).toBe('Fujifilm Instax WIDE');
  });

  it('lets every automatic part be switched off', () => {
    const src = { date: '2026:11:30 12:34:56', film: 'Polaroid 600', shutterS: 1 / 125, aperture: 2.8, iso: 400 };
    expect(buildInstantCaption(src, { date: false })).toBe('Polaroid 600 1/125 f/2.8 ISO 400');
    expect(buildInstantCaption(src, { film: false })).toBe('2026 11 30\n1/125 f/2.8 ISO 400');
    expect(buildInstantCaption(src, { shutter: false, aperture: false, iso: false })).toBe('2026 11 30\nPolaroid 600');
    expect(buildInstantCaption(src, { date: false, film: false, shutter: false, aperture: false, iso: false })).toBe('');
    expect(buildInstantCaption(src, { dateStyle: 'dot' })).toBe('2026.11.30\nPolaroid 600 1/125 f/2.8 ISO 400');
    expect(INSTANT_DATE_STYLES.map((style) => style.id)).toEqual(['space', 'dash', 'dot']);
  });

  it('uses a custom template, supports Chinese, and keeps it out of the request otherwise', () => {
    expect(instantCaptionBytes('中文')).toBe(6);
    expect(instantCaptionFontCss('2026 11 28')).toContain('Patrick Hand');
    expect(instantCaptionFontCss('2026 11 28 中文')).toContain('Ma Shan Zheng');
    expect(buildInstantCaption({ custom: '  hello\nworld  ' })).toBe('hello\nworld');
    expect(buildInstantCaption({ custom: '拍立得' })).toBe('拍立得');
    const src = { date: '2026:11:30 12:34:56', film: 'Polaroid 600 (estimated)', shutterS: 1 / 125, aperture: 2.8, iso: 400 };
    expect(buildInstantCaption({ ...src, custom: '{date} / {film}' }, { dateStyle: 'dash' })).toBe('2026-11-30 / Polaroid 600');
    expect(buildInstantCaption({ ...src, custom: '{shutter} {aperture} {iso}' })).toBe('1/125 f/2.8 ISO 400');
    expect(buildInstantCaption({ ...src, custom: '{date}\n中文备注' })).toBe('2026 11 30\n中文备注');
    // Four lines are the host's limit; a fifth is dropped rather than cut mid-way.
    expect(buildInstantCaption({ custom: 'one\ntwo\nthree\nfour\nfive' })).toBe('one\ntwo\nthree\nfour');
    // 200 UTF-8 bytes, not 200 UTF-16 units: 66 Chinese characters fit.
    expect(Array.from(buildInstantCaption({ custom: '中'.repeat(70) })).length).toBe(66);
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
    expect(instantFrameRequest('polaroid_600', true, '', { paper: 'black' })).toEqual({
      family: 'polaroid600', paper: 'black',
    });
    // The default is the stock paper; it does not need a wire field.
    expect(instantFrameRequest('polaroid_600', true, '', { paper: 'auto' })).toEqual({
      family: 'polaroid600',
    });
  });
});
