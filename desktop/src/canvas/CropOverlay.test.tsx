import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { computeLayout } from './layout';
import { CropOverlay } from './CropOverlay';

it('projects the crop, eight handles and straighten guide in CSS pixels on a HiDPI canvas', () => {
  const layout = computeLayout({ width: 1000, height: 800 }, { width: 1000, height: 1000 },
    GEOMETRY_DEFAULT, false, { fit: true, zoom: 1, cx: 0.5, cy: 0.5 }, 0);
  const markup = renderToStaticMarkup(<CropOverlay layout={layout} geometry={GEOMETRY_DEFAULT} dpr={2}
    line={{ from: { x: 0, y: 0 }, to: { x: 1, y: 1 } }} />);
  expect(markup).toContain('points="50,0 450,0 450,400 50,400"');
  expect(markup.match(/<rect /g)).toHaveLength(8);
  expect(markup).toContain('x1="50" y1="0" x2="450" y2="400"');
});
