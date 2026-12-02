// The instant border table exists twice: once for the canvas (TypeScript) and
// once for the exported card (C++). The frontend test file cannot read the
// engine header (browser tsconfig has no `node:fs`), so this Node-side check
// keeps the two lists in step. A style on one side only is a border that
// silently changes colour when the file is written.

import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { INSTANT_PAPER_STYLES } from '../src/shared/instantFrame';

describe('instant paper table', () => {
  it('matches kPapers in engine/host/instant_frame.hpp', () => {
    const header = readFileSync(new URL('../../engine/host/instant_frame.hpp', import.meta.url), 'utf8');
    const start = header.indexOf('inline constexpr PaperRow kPapers[] = {');
    expect(start).toBeGreaterThanOrEqual(0);
    const block = header.slice(start, header.indexOf('inline constexpr uint8_t kRainbow'));
    const hostIds = [...block.matchAll(/\{"([a-z]+)",/g)].map((match) => match[1]);
    expect(hostIds).toEqual(INSTANT_PAPER_STYLES.map((style) => style.id));
  });
});
