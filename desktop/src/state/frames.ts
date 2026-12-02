// frames.ts — the pixels on the canvas, outside the reactive store (a 45 MP
// frame is 180 MB; the store carries a version number instead).

import type { DisplayImage, DisplayRender } from '@shared/displayImage';

export const frameImages: {
  /** Display-tagged rgba8/rgba16; render_view already applied the grade and geometry. */
  print: DisplayRender | null;
  /** Current decoded source, display-tagged; embedded preview only while loading. */
  original: DisplayImage | null;
} = { print: null, original: null };
