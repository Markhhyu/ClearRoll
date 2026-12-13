import { describe, expect, it } from 'vitest';
import en from '../../../assets/i18n/en.json';
import zhHans from '../../../assets/i18n/zh-Hans.json';

/** The Windows build must never teach macOS key symbols (UX review F1). */
describe('Windows copy', () => {
  it('translates every message with the same interpolation parameters', () => {
    expect(Object.keys(zhHans)).toEqual(Object.keys(en));
    const parameters = (message: string) =>
      [...new Set([...message.matchAll(/\{\{(\w+)\}\}/g)].map((match) => match[1]))].sort();
    for (const key of Object.keys(en) as (keyof typeof en)[]) {
      expect(parameters(zhHans[key]), key).toEqual(parameters(en[key]));
    }
  });

  it('describes missing Windows updates without referring to other platforms', () => {
    for (const table of [en, zhHans]) {
      const message = table['settingsPages.noWindowsX64PackageWasFoundIn'];
      expect(message).toContain('Windows x64');
      expect(message).not.toMatch(/macOS|Darwin/i);
    }
  });

  it('never shows Command or Shift glyphs', () => {
    for (const [name, table] of Object.entries({ 'en.json': en, 'zh-Hans.json': zhHans })) {
      const text = JSON.stringify(table);
      expect(text.includes('⌘'), `${name} contains a Command glyph`).toBe(false);
      expect(text.includes('⇧'), `${name} contains a Shift glyph`).toBe(false);
    }
  });
});
